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
4. **画面丰富度与短视频节奏增强（快切 + 音效库 + Remotion 建模/原理动画）**：
   - **短视频快切多镜头**：素材充足时优先做快节奏多切镜头（结合 J/L-cut 声画交错、4K 无损细节推近/换景别与未使用 B-roll 插切），开箱与口播讲解段尽量避免单镜超过 `3–4 秒` 静止不动，平均单镜约 `1.8–2.8 秒`；音箱/产品原声试听段可保持流畅听感，但在切换音源或特写时仍可干净切镜。
   - **本地音效库（`20_Library/SFX/`）**：充分选用 `wyzowl_cc0/` 与 `wyzowl_sfx_kit/` 全套音效，覆盖快速切镜与转场（`whoosh`/`swish`/`swipe`/`rev_whoosh`/`zip`）、开箱与机械拟音（`props-tape`/`props-box-open`/`click-latch`/`mechanical-lock`/`impact-light-firm`/`shutter_light`）、浮标与数据弹出（`pop`/`data_tick`/`writing-*`）以及成功点亮/收束（`sparkle`/`chime`/`sting`/`shimmer`/`boom_hit_soft`），按 `sounds_subset.json` 的 `sync_at` 偏移做采样级对齐；2–3 分钟成片建议 `45–75+` 处有动机节点，峰值控制在 **`-10 ~ -15 dBFS`**（主转场/重动作/动效点亮 `-10 ~ -13 dBFS`，轻量微点击/浮标 `-13 ~ -16 dBFS`，确保手机外放清晰可闻且不抢人声；纯音箱/原声实听段严格保持静音 `0.0`）。
   - **Remotion + 已有建模数据小动画（Timeline / PiP）**：
     - **适用场景**：解释外壳/结构堆叠、3D 打印件公差与卡扣、电子模块内部布局、通信链路（如 BLE → MQTT → HA），或成品阶段未补拍视频、需衔接高清成品照片做视觉升级时。
     - **素材来源红线**：**必须复用已有真实建模文件**（优先 `.glb` 直载入 Remotion `@remotion/three` / Three.js；或 `.step`/`.stl`/build123d 渲染图做分层爆炸视差动画），严禁凭空捏造与实物不符的假模型。
     - **两种合成形态**：
       1. **时间轴独立切镜（Timeline Cutaway）**：渲染 `3–6 秒` 亮白/浅灰 Apple Editorial 风格 3D 爆炸拆解、平滑环绕旋转或架构数据流动画（`60000/1001` 或 `60 fps` 转精确有理数 CFR，Rec.709），直接切入主时间轴并配套 `whoosh`/`mechanical-lock`/`pop` 音效。
       2. **画中画叠加（Picture-in-Picture / Alpha Overlay）**：用 Remotion 导出带透明通道的 `ProRes 4444 (yuva444p10le)` 或圆角半透明精装卡片，悬浮叠加在实拍装机、口播讲解或成品照片（配合轻微 Ken Burns 推镜）之上，实时指示内部零件与接口位置。
     - **统一视觉与工程纪律**：调用仓内 `.agents/skills/remotion-*` 技能规范编写，字体统一苹方 / 思源黑体、零暗色重底框、零价格；Remotion 源码留存在项目 `remotion/` 或 `edit/vN/remotion/` 以保证全量可复现。
5. **封面（B 站 / 抖音 / 小红书全平台统一双比例）**：
   - 统一出 **`4:3`（横版）与 `3:4`（竖版）两版封面**（B 站新版同样需要 4:3 + 3:4 双比例封面，无需单独做 16:9）；构图采用人物正面自然姿势或极简亮白实拍主图；封面与标题严禁放价格（避免平台限流），视频正文口播可呈现价格。
6. **质检、远程审片、归档与自动投草稿箱**：
   - 审阅迭代默认导出 **`1080p @ 5–6 Mbps`** 审片版（快速拉流零卡顿），通过 `review_server.py` 远程审片工作台打点批注。
   - 定版后一键切换 `--res 4k` **默认仅输出最高画质母带**（`4K @ 30 Mbps`，抖音 / B 站 / 小红书全平台统一上传 4K，不再单独输出 `1080p` 抖音版），运行 `python -m creator_kit.qc` 全检通过后，执行 `python -m creator_kit.publish_immich` 备份到 NAS 输出目录并上传成片 + `4:3`/`3:4` 双版封面至 Immich `Creator_Out` 相册。
   - 如需自动投草稿箱（B 站 / 抖音 / 小红书），在已登录 Chrome 的 macOS 端运行 `creator-draft-upload --platform <bilibili|douyin|xiaohongshu> --video <4k.mp4> --cover-4x3 <4x3.jpg> --cover-3x4 <3x4.jpg> --title ... --desc-file ...`（内置 ASCII 路径硬链、`app.setValue()`、MRTR 防超限分批、AX 封面按钮确认与严禁自动发布红线）。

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
