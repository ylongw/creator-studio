# Creator Studio — AI 视频剪辑与交付规范（跨平台：macOS / Windows）

本文件是 AI Agent 在 macOS 与 Windows 双端执行视频剪辑、质检、审片与定版交付时的统一约束规范。

---

## 1. 核心原则

1. **双端同一套代码与视觉风格**：
   - 严禁在项目渲染脚本中硬编码平台路径或编码器；统一调用 `creator_kit`：
     - 硬件编解码：`creator_kit.platform_hw.detect_hardware()`（macOS 走 `videotoolbox` + `aac_at`，Windows NVIDIA 走 `cuda` + `h264_nvenc` + `aac`，无 GPU 自动降级 `libx264`）。
     - 排版字体：`creator_kit.fonts`（macOS 用 **苹方 PingFang SC** + Helvetica Neue + Menlo；Windows 用 **思源黑体 Source Han Sans / Noto Sans SC** + Segoe UI + Consolas）。
     - 图形与字幕：`creator_kit.motion_gfx`（纯白大字 + 局部柔影，无描边、无暗色重底框）。
2. **先拷贝到本地 SSD 再剪辑（NAS 原片绝对只读）**：
   - 使用 `python -m creator_kit.ingest` 从配置的 NAS 共享目录将素材**只读拷贝**并校验 SHA-256 至本地项目 `10_Projects/<项目名>/footage/`。
   - **禁止直接在 SMB 网络共享上原地解码渲染**，也**严禁修改、重命名或删除 NAS 原始素材**。
   - 素材一旦落入项目 `footage/`，即视为本项目权威只读原片，后续改版不得覆写。
3. **两阶段渲染（远程快速审片 → 定版满画质母带）**：
   - **审阅迭代版**（`--res review`）：默认导出 `1080p`、`5–6 Mbps` VBR H.264 + `+faststart`，供审片台远程零卡顿审阅与打点批注。
   - **定版发布母带**（`--res 4k`）：审片确认通过后一键切换输出 `4K`、`30 Mbps` VBR H.264（`48 kHz / 320 kbps` AAC、Rec.709），配 4:3 与 3:4 双版封面。
4. **画面丰富度与短视频节奏增强（快切镜头 + 音效库 + Remotion 3D 建模/原理动画）**：
   - **短视频快切节奏**：素材充足时优先高频切换景别/机位与 B-roll 插切（J/L-cut 声画分离、4K 无损细节推近、动作连切），常规开箱与讲解段落平均单镜控制在约 `1.8–2.8 秒`，避免单镜头长时间静止（音箱/设备原声实听段除外，保留完整听感）。
   - **本地共享音效库（`20_Library/SFX/`）**：剪辑时须充分调用本地 44 支音效库（`wyzowl_cc0/` 与 `wyzowl_sfx_kit/`，按 `sounds_subset.json` 的 `sync_at` 或瞬态峰值采样级对齐），为快速切镜、章节转场、开箱/插拔/按键拟音、参数浮标弹出及 Remotion 动效内部节奏点配置清晰可闻的音效（2–3 分钟短片一般 `45–75+` 处；主转场/强动作峰值 `-10 ~ -13 dBFS`，轻量浮标/微点击 `-13 ~ -16 dBFS`，经限幅器确保整片真峰值 `≤ -1.0 dBTP`、清晰有存在感且不压过人声；纯原声试听段严禁叠音效与 BGM）。
   - **Remotion + 已有建模文件小动画（时间轴切镜 / 画中画叠加）**：当项目具备已有 3D 建模数据（`.glb` / `.step` / `.stl` / build123d 渲染资产）或需要直观解释内部堆叠、走线、系统通信链路，以及后期实物仅拍了照片未补拍视频时，优先调用仓内 `.agents/skills/remotion-*` 技能，基于**真实建模文件**（如 `@remotion/three` / Three.js 加载 `.glb` 做 3D 爆炸拆解与平滑旋转，或 React/SVG 制作数据流/架构动效）渲染对齐主工程帧率（`60000/1001`）的独立片段或透明通道画中画（PiP），插入时间轴或叠加于实拍/成品照片之上，提升画面丰富度与解释力。
5. **版本不可覆盖与全量可复现**：
   - 每次改版新建 `edit/vN/`，不覆盖旧版本；保留 `build_manifest.py`、`manifest.json`、`edl.md`、`render.py`、`commands.sh`、`qc/`、`specs.md`、`report.md`（若包含 Remotion 工程则一并留存于项目 `remotion/` 或 `edit/vN/remotion/` 目录）。
   - 所有私有路径、IP、API Key、Webhook 仅存于本地 `.env` 与 `local.config.json`（均被 `.gitignore` 忽略），**绝不提交到 Git**。
6. **定版交付与安全发布**：
   - 定版后使用 `python -m creator_kit.publish_immich` 将 **4K 成片 + 4:3 / 3:4 两张封面** 同步备份到 NAS 输出目录，并通过 Immich REST API 流式上传归入目标相册（默认 `Creator_Out`），**严禁绕过 API 直接操作 Immich 存储目录**；最后由创作者在手机端手动发布至抖音等平台，避免自动化风控限流并保留原生音乐/定位能力。

---

## 2. 工作流路由

- **日常随拍 / 运动相机（如 Insta360 Luna Ultra 等自带机内防抖）**：遵循 [workflows/daily-vlog-workflow.md](workflows/daily-vlog-workflow.md)——跳过 Gyroflow 增稳，快速拉片 → 口播转写（`creator_kit.asr`）→ 粗剪出审片版 → 远程打点微调 → 定版 4K 交付。
- **数码产品开箱 / 深度评测（含 A7C II 预处理与官网参数卡）**：遵循 [workflows/tech-video-workflow.md](workflows/tech-video-workflow.md)——仅 Sony A7C II 手持素材按需调用 `preprocess/gyroflow/` 与 `preprocess/slog3/`。
- **一图流参数对比 Live Photo**：遵循 [workflows/livephoto-compare-workflow.md](workflows/livephoto-compare-workflow.md) 与 `.agents/skills/`（Remotion 技能）。
