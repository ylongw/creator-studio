# 数码产品视频剪辑工作流（v0.4 · 跨平台版）

> 适用平台：macOS（Apple Silicon VideoToolbox + 苹方）与 Windows（NVIDIA NVENC CUDA + 思源黑体）。
> 核心执行方式：AI + Python + FFmpeg + `creator_kit` + Remotion，独立 EDL/manifest 与可复现脚本渲染。

---

## 1. 流程总览

1. **素材入库与预处理**：
   - **只读拉片**：通过 `python -m creator_kit.ingest` 将 NAS 相机中转箱或临时 `00_Inbox/` 素材拷贝/分流至 `10_Projects/<项目名>/footage/`；落盘后严守原片只读边界。
   - **Sony A7C II 专属预处理（按需）**：
     - 仅 Sony A7C II 手持镜头且含 RTMD 陀螺仪轨时，调用 `preprocess/gyroflow/stabilize.py` 做增稳与果冻校正；固定机位或带机内防抖的运动相机无需此步。
     - S-Log3 素材调用 `preprocess/slog3/build_luts.py` + `render_709.py` 输出 10-bit 4:2:2 Rec.709 中间片。
2. **粗剪 → 成片（脚本化可复现）**：
   - 每次改版新建 `edit/vN/`，不覆盖旧版本；保存 `edl.md`、`manifest.json`、`render.py`、`commands.sh`、`qc/`、`specs.md`、`report.md`。
   - 渲染脚本统一导入 `creator_kit.platform_hw`（自动切换 VideoToolbox / NVENC / libx264）、`creator_kit.fonts`（macOS 苹方 / Windows 思源黑体）与 `creator_kit.motion_gfx`。
   - 人声加速用 `atempo` / `rubberband` 保调，不用简单重采样变调。
3. **官网参数增强（数码产品默认必做）**：
   - 从品牌官网抓取一手国行参数，先输出「片中参数卡清单 + 片尾总表」报审，确认后再入片。
   - 卡片配官网透明底实物图（不用 AI 生成产品图）；片尾完整总表停留 8–10 秒，参数卡停留 6–8 秒。
4. **封面**：
   - 出 **4:3** 与 **3:4** 两版，人物正面自然姿势；封面与标题不放价格（避免平台限流），视频正文可呈现价格。
5. **质检、远程审片与交付**：
   - 审阅迭代默认导出 **`1080p @ 5–6 Mbps`** 审片版（快速拉流零卡顿），通过 `review_server.py` 远程审片工作台打点批注。
   - 定版后一键切换 `--res 4k` 输出 `4K @ 30 Mbps` 母带，运行 `python -m creator_kit.qc` 全检通过后，执行 `python -m creator_kit.publish_immich` 备份到 NAS 输出目录并上传成片 + 双版封面至 Immich `Creator_Out` 相册。

---

## 2. 视觉、字幕与音频统一标准

### 字幕与极简标注
- **字体**：macOS 使用 **PingFang SC**（英文字标 Helvetica Neue），Windows 使用 **思源黑体 Source Han Sans / Noto Sans SC**（英文字标 Segoe UI）。
- **风格**：单色纯白大字 + 局部柔影，无描边、无暗色重底框、无冗余数据来源脚注或花哨霓虹角标；4K 字幕参考 `160–180 px`（1080p 按 `0.5×` 缩放），单行宽度 `≤ 80%`。
- **清单类表格**：仅在多条目逐项打勾清单时使用克制浅色毛玻璃底板，高度随条目贴合、底部零多余留白。
- **人称**：口播字幕使用第一人称；参数卡与说明卡标题中性客观。

### 音频响度
- 人声：约 **`-16 LUFS`**
- 有人声时 BGM：比人声低 `12–15 dB`（约 **`-28 ~ -30 LUFS`**）
- 无人声段 BGM：**`-20 ~ -22 LUFS`**
- 整片响度：**`-16 LUFS`**，真峰值 **`≤ -1 dBTP`**
- BGM 仅使用免版税 / 原创已审批曲库。

### 编码与硬件加速规范
- **两阶段预设**：
  - 审阅版（`review`）：`1920×1080`（或 `1080×1920`），精确原片有理数帧率 CFR，`5M–6M` VBR H.264 High (`avc1`)，`AAC 192k`，`+faststart`。
  - 终版母带（`4k`）：`3840×2160`（或 `2160×3840`），精确有理数帧率 CFR，`30M` VBR H.264 High (`avc1`，建议范围 `20–50M`)，`AAC 48kHz 320kbps` 立体声，Rec.709 (`tv` / `bt709`)，`+faststart`。
- **性能优化**：先将源片缩放至目标画布尺寸再做调色与叠加；字幕叠加层严格使用 `overlay=...:format=yuv420` SIMD 混合避免 CPU `yuv420p↔rgba` 瓶颈。
