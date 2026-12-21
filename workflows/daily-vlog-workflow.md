# 日常随拍轻量极速剪辑工作流（运动相机 / 手机日常）

适用场景：自带机身防抖的运动相机（如 Insta360 Luna Ultra 等）或手机日常 Vlog / 生活记录，目标是在家中主机（Windows RTX 4070 Ti 或 macOS）高效出片，外出远程低码率审片，定版后 4K 成片与封面直入 Immich `Creator_Out` 相册供手机手动发布。

---

## 1. 标准目录结构

```text
<WORKSPACE>/
├── 10_Projects/
│   └── YYYY-MM-DD_<Topic>/
│       ├── footage/              # 从 NAS 只读拉取到本地 SSD 的原片（落盘后只读）
│       │   └── main_cam/
│       ├── edit/
│       │   ├── v1/               # 审片版（1080p @ 5M）+ manifest.json + qc/ + review_notes.json
│       │   └── v2/               # 按批注迭代
│       ├── covers/               # 4:3 与 3:4 双版封面
│       └── release/              # 4K 终版母带 + 定版双封面 + publish_copy.md
└── 20_Library/                   # 本地商用/私人 LUT、SFX 与 BGM（不入 Git）
```

---

## 2. 端到端 6 步流程

1. **只读拉片到本地 NVMe**：
   ```bash
   python -m creator_kit.ingest --project 2026-12-21_Daily_Vlog --camera luna --date 2026-12-21
   ```
   - 仅从 NAS 只读拷贝，跳过 `.lrv` 预览代理并校验 SHA-256；**不需要 Gyroflow 增稳**。
2. **口播转写与选段**：
   ```bash
   python -m creator_kit.asr <project>/footage/main_cam/CLIP.mp4 --out-dir <project>/edit/v1/assets
   ```
   - Windows 自动启用 `faster-whisper` CUDA（数秒完成），输出带词级时间戳的 `.srt` / `.transcript.json`。
3. **脚本化剪辑与 1080p 远程审片渲染**：
   - 使用 `creator_kit.platform_hw`（`preset="review"` → `1080p @ 5M`、`+faststart`）与 `creator_kit.fonts`（macOS 苹方 / Windows 思源黑体）、`creator_kit.motion_gfx`（纯白大字软阴影字幕，字号适配手机端，无描边、无暗框）。
   - 人声约 `-16 LUFS`，有人声时 BGM `-28 ~ -30 LUFS`，无人声段 `-20 ~ -22 LUFS`，整片 `-16 LUFS`、真峰值 `≤ -1 dBTP`。
   - 保持精准有理数帧率（如 `60000/1001` 或 `30000/1001`），人声加速使用 `atempo` 保调。
4. **自动质检与远程打点审阅**：
   ```bash
   python -m creator_kit.qc <project>/edit/v1/<draft>_1080p.mp4
   ```
   - 将审片台直达链接发给创作者（外出访问 `review_url` 对应的 HTTPS 审片台），创作者在 MacBook / iPad / 手机上逐帧看片、像素打点批注，一键复制反馈交回 AI 迭代至满意版本。
5. **定版满画质 4K 渲染 & 双版封面**：
   - 确认定版后一键切换 `--res 4k` 输出 `3840×2160`（或竖屏 `2160×3840`）、`30M` VBR H.264 + `AAC 48kHz 320kbps` Rec.709 终版母带到 `release/`；
   - 出 **4:3** 和 **3:4** 两版封面（人物正面自然姿势，封面与标题不放价格防限流），同时写好 `release/publish_copy.md`（标题 + 标签文案）。
6. **一键备份 NAS 并推送至 Immich `Creator_Out`**：
   ```bash
   python -m creator_kit.publish_immich \
     <project>/release/<final_4k>.mp4 \
     <project>/release/<cover_4x3>.jpg \
     <project>/release/<cover_3x4>.jpg \
     --album Creator_Out \
     --nas-subfolder 2026/<project_name> \
     --title "成片已就绪" \
     --copy-file <project>/release/publish_copy.md
   ```
   - 成片与两张封面自动归档至 NAS 并入库 Immich `Creator_Out` 相册；创作者空闲时在手机 Immich 保存原画，打开抖音 App 手动选配热门音乐/定位发布。
