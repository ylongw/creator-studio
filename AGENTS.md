# Creator Studio — AI 视频剪辑与交付规范（跨平台：macOS / Windows）

本文件是 AI Agent 在 macOS 与 Windows 双端执行视频剪辑、质检、审片与定版交付时的统一约束规范。

---

## 1. 核心原则

1. **双端同一套代码与视觉风格**：
   - 严禁在项目渲染脚本中硬编码平台路径或编码器；统一调用 `creator_kit`：
     - 硬件编解码：`creator_kit.platform_hw.detect_hardware()`（macOS 走 `videotoolbox` + `aac_at`，Windows NVIDIA 走 `cuda` + `h264_nvenc` + `aac`，无 GPU 自动降级 `libx264`）。
      - 排版字体：`creator_kit.fonts`（macOS 用 **苹方 PingFang SC** + Helvetica Neue + Menlo；Windows 用 **思源黑体 Source Han Sans / Noto Sans SC** + Segoe UI + Consolas）。
      - 图形与字幕：`creator_kit.motion_gfx`（纯白大字 + 局部柔影，无描边、无暗色重底框）。
      - 画面滤镜预设：`creator_kit.looks` + `presets/looks/`（数据驱动注册表，内置通用版 `sony_a7c2_nt` 柔和泛白 33³ `.cube` LUT、`clean_natural` 与 `a7c2_photo_match`；新增画面风格只需加 JSON / `.cube`，不改引擎代码）。
      - 人声效果预设：`creator_kit.voice_fx` + `presets/voice/`（数据驱动注册表，内置 `luna_builtin_dereverb` WPE 盲去混响 + 自动房间箱声检测衰减 + 近讲塑形，以及 `wireless_mic_clean` 无线麦轻量原声保真）。
2. **先拷贝到本地 SSD 再剪辑（NAS 原片绝对只读）**：
   - 使用 `python -m creator_kit.ingest` 从配置的 NAS 共享目录将素材**只读拷贝**并校验 SHA-256 至本地项目 `10_Projects/<项目名>/footage/`。
   - **禁止直接在 SMB 网络共享上原地解码渲染**，也**严禁修改、重命名或删除 NAS 原始素材**。
   - 素材一旦落入项目 `footage/`，即视为本项目权威只读原片，后续改版不得覆写。
3. **两阶段渲染（远程快速审片 → 定版满画质母带）**：
   - **审阅迭代版**（`--res review`）：默认导出 `1080p`、`5–6 Mbps` VBR H.264 + `+faststart`，供审片台远程零卡顿审阅与打点批注。
   - **定版发布母带**（`--res 4k`）：审片确认通过后**默认仅输出最高画质版本**（`4K`、`30 Mbps` VBR H.264、`48 kHz / 320 kbps` AAC、Rec.709），**抖音 / B 站双视频平台统一上传最高画质（4K），不再单独渲染或保留 `1080p` 抖音版**（小红书仅用于日常独立图文，排除在视频工作流之外）；封面统一配 **`4:3`（横版）与 `3:4`（竖版）双比例封面**（无需单独出 `16:9` 封面）。
4. **稳节奏清晰叙事与视听增强（低噪克制 + 音效库 + Remotion 建模/原理动画）**：
   - **路人友好稳节奏**：遵循 [workflows/style-guide.md](workflows/style-guide.md)，平均单镜控制在 **`2.4–3.2 秒`**（避免 0.5–1.0s 高频碎切导致信息熵过高），`40%–55%` 精炼引路口播 + `45%–60%` 直观实拍/动画（音箱/设备原声实听段保留完整听感）。
   - **本地共享音效库（`20_Library/SFX/`）与声道互斥铁律**：调用共享音效库并严格遵守 **「有旁白不叠杂音效，人声前后留 120 ms 保护区，`voice_sfx_overlap_count == 0`」**——常规 90–120 秒短片控制 **`18–38` 条**干净拟音/转场音（峰值 `-12 ~ -15 dBFS`，相邻音效间隔 `≥ 0.60 s`，整片 `-16 LUFS ± 1.0`、真峰值 `≤ -1.5 dBTP`；纯音箱/原声实听段严禁叠音效与 BGM）。
   - **Remotion + 已有建模文件小动画（时间轴切镜 / 画中画叠加）**：当项目具备已有 3D 建模数据（`.glb` / `.step` / `.stl` / build123d 渲染资产）或需要直观解释内部堆叠、走线、系统通信链路，以及后期实物仅拍了照片未补拍视频时，优先调用仓内 `.agents/skills/remotion-*` 技能，基于**真实建模文件**（如 `@remotion/three` / Three.js 加载 `.glb` 做 3D 爆炸拆解与平滑旋转，或 React/SVG 制作数据流/架构动效）渲染对齐主工程帧率（`60000/1001`）的独立片段或透明通道画中画（PiP），插入时间轴或叠加于实拍/成品照片之上，提升画面丰富度与解释力。
5. **版本不可覆盖与全量可复现**：
   - 每次改版新建 `edit/vN/`，不覆盖旧版本；保留 `build_manifest.py`、`manifest.json`、`edl.md`、`render.py`、`commands.sh`、`qc/`、`specs.md`、`report.md`（若包含 Remotion 工程则一并留存于项目 `remotion/` 或 `edit/vN/remotion/` 目录）。
   - 所有私有路径、IP、API Key、Webhook 仅存于本地 `.env` 与 `local.config.json`（均被 `.gitignore` 忽略），**绝不提交到 Git**。
6. **定版交付与安全草稿投放**：
   - 定版后使用 `python -m creator_kit.publish_immich` 将 **4K 成片 + `4:3` / `3:4` 双比例封面** 同步备份到 NAS 输出目录，并通过 Immich REST API 流式上传归入目标相册（默认 `Creator_Out`），**严禁绕过 API 直接操作 Immich 存储目录**。
   - **一键自动投草稿箱与双平台排期台账（`creator-draft-upload` + `creator_kit.publish_ledger`）**：macOS 端可通过 Codex Computer Use（真实 Chrome，零 CDP 指纹，带 3 ms 锁屏预警、`caffeinate` 上传期防自动休眠锁屏与 `SkyComputerUseService` 自动回收）将成片 + **`4:3` / `3:4` 双封面** + 标题/标签/简介一键自动上传至 **抖音 / B 站草稿箱**，并在审片台 **发布排期看板（`/schedule`）** 自动记账与按每日 1 条节奏推荐排期；**绝对禁止自动点击最终公开「发布 / 立即投稿」按钮**，由创作者在草稿箱核验后手动发布或开启平台官方「定时发布」。

---

## 2. 工作流路由

- **全项目统一风格基准（必读）**：所有视频项目默认遵循 [workflows/style-guide.md](workflows/style-guide.md)（零基础路人友好 · `2.4–3.2 s/镜` 稳节奏低噪 · `40%–55%` 引路口播 + 声道互斥 `voice_sfx_overlap=0` · Apple Editorial 亮白动效 · 全平台 `4:3 + 3:4` 双封面）。
- **日常随拍 / 运动相机（如 Insta360 Luna Ultra 等自带机内防抖）**：遵循 [workflows/daily-vlog-workflow.md](workflows/daily-vlog-workflow.md)——跳过 Gyroflow 增稳，快速拉片 → 口播转写（`creator_kit.asr`）→ 粗剪出审片版 → 远程打点微调 → 定版 4K 交付。
- **数码产品开箱 / 深度评测（含 A7C II 预处理与官网参数卡）**：遵循 [workflows/tech-video-workflow.md](workflows/tech-video-workflow.md)——仅 Sony A7C II 手持素材按需调用 `preprocess/gyroflow/` 与 `preprocess/slog3/`。
- **一图流参数对比 Live Photo**：遵循 [workflows/livephoto-compare-workflow.md](workflows/livephoto-compare-workflow.md) 与 `.agents/skills/`（Remotion 技能）。
