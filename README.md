# Creator Studio

一个面向 **macOS + Windows 双端统一** 的 AI 辅助视频剪辑工作流、跨平台渲染与质检工具库、Immich 成片交付器与大屏远程审片工作台（原 `video-review-tool` 全面升级合并版）。

> Cross-platform (**macOS Apple Silicon + Windows NVIDIA NVENC**) AI-assisted video editing workflow, unified typography/motion graphics kit, verified NAS read-only ingest, Immich album delivery (`Creator_Out`), and zero-dependency Cinema Video & Cover Review Studio.

---

## 一仓统一的核心能力

1. **双端一致的剪辑与渲染管线 (`creator_kit/`)**：
   - **自动硬件编解码 (`platform_hw.py`)**：macOS 走 Apple VideoToolbox (`h264_videotoolbox` + `aac_at`)；Windows NVIDIA GPU 走 CUDA + `h264_nvenc` + `aac`；无独显环境自动降级 `libx264`。
   - **双端视觉风格一致的字体映射 (`fonts.py`)**：macOS 使用 **苹方 (`PingFang SC`)** + `Helvetica Neue` + `Menlo`；Windows 使用 **思源黑体 (`Source Han Sans SC` / `NotoSansSC-VF.ttf`)** + `Segoe UI` + `Consolas`。
   - **可复用画面滤镜与人声效果预设 (`looks.py` + `voice_fx.py` + `presets/`)**：采用数据与引擎分离架构，内置通用版 **Sony A7C2 `NT` 柔和泛白 33³ 3D LUT (`sony_a7c2_nt`)** 与 **Luna 内置麦 WPE 盲去混响近讲预设 (`luna_builtin_dereverb`)**；新增滤镜或人声风格只需在 `presets/` 增加 JSON / `.cube`，无需改引擎代码。
   - **两阶段渲染预设**：审阅阶段默认输出 `1080p @ 5–6M`（远程手机/电脑拉流零卡顿），定版后**全平台统一仅输出最高画质 `--res 4k`（`4K @ 30M` Rec.709 母带）**。
   - **安全拉片与质检 (`ingest.py` / `qc.py` / `asr.py`)**：从 NAS 共享只读拷贝并 SHA-256 校验至本地 SSD `footage/`（永不原地改删 NAS 原片）；Windows CUDA `faster-whisper` 极速口播转写；自动化 `-16 LUFS` 响度、真峰值、黑场/静音、PTS 与抽帧拼板质检。
2. **大屏视频 & 封面远程审片与排期工作台 (`review_server.py` / `server/` / `static/`)**：
   - 零外部依赖（Python 3.10+ 标准库 + 原生 ES Modules），支持 **视频审阅台 (`/`)**、**封面审阅台 (`/covers`)** 与 **抖音 + B 站发布排期看板 (`/schedule`)**。
   - **Figma 风格画面像素打点 (`@(px_x, px_y)`)**、同时间戳 A/B 版本对比、HTTP `206` 字节流瞬时拖动、按需硬件加速 `1080p` 流畅代理（支持 macOS VideoToolbox + Windows NVENC + libx264 回退）、`/api/health` 健康检查与 `Sec-Fetch-Site: cross-site` 跨站写防护。
3. **定版归档与 Immich `Creator_Out` 交付 (`publish_immich.py`)**：
   - 审核定版后一键备份 4K 成片 + 4:3 / 3:4 双封面到 NAS 输出归档，同时通过官方 Immich REST API 4 MiB 分块流式上传并自动归入指定相册（默认 `Creator_Out`，可选发 Bark 通知附带发布文案），方便空闲时在手机端手动发布至抖音等平台，零风控且保留原生音乐/定位能力。
4. **A7C II 预处理 (`preprocess/`) & Remotion Skills (`.agents/skills/`)**：
   - 仅 Sony A7C II 手持/灰片按需调用 `preprocess/gyroflow/` 与 `preprocess/slog3/`（已适配 Windows/macOS）；日常自带防抖相机（如 Insta360 Luna Ultra）直接跳过预处理。

---

## 目录结构

```text
creator-studio/
├── AGENTS.md                         # AI Agent 双端统一剪辑接管规范
├── workflows/                        # 日常随拍 / 数码开箱 / 一图流 Live Photo 工作流文档
├── creator_kit/                      # 跨平台核心剪辑、滤镜/人声预设、拉片、转写、质检与交付库
├── presets/                          # 数据驱动预设注册表（looks/*.json + luts/*.cube，voice/*.json）
├── preprocess/                       # A7C II 专属 Gyroflow 增稳与 S-Log3 ACES2 还原
├── review_server.py                  # 审片工作台入口（兼容原 video-review-tool 命令）
├── server/ & static/                 # 审片台后端与前端（v3 Cinema Studio，支持 NAS 只读无转码模式）
├── deploy/nas-review/                # NAS 轻量只读审片台 Docker 镜像与 Compose 模板
├── scripts/                          # macOS LaunchAgent 与 Windows Scheduled Task 安装脚本
├── .agents/skills/                   # Remotion 跨平台技能包
├── local.config.example.json         # 本机路径与服务脱敏模板（复制为 local.config.json）
├── .env.example                      # 凭据环境变量模板（复制为 .env，绝不入 Git）
└── tests/                            # 审片台与 creator_kit 全量单元测试
```

---

## 快速开始（macOS & Windows）

### 1. 克隆并准备本机配置（不入 Git）

```bash
git clone https://github.com/ylongw/creator-studio.git
cd creator-studio
cp local.config.example.json local.config.json
cp .env.example .env
cp config.example.json config.json
```

编辑 `local.config.json` 与 `.env`，填入本机工作根目录、NAS 共享路径、Immich 地址与最小权限 API Key。

### 2. 安装 Python 依赖

```bash
# 使用 uv（推荐）
uv venv && uv pip install -e .
# 如需口播转写（Windows RTX GPU 推荐）
uv pip install -e ".[asr]"
```

- **Windows 字体**：确保系统已安装思源黑体（`NotoSansSC-VF.ttf` 或 `SourceHanSansSC-*.otf`）。
- **macOS 字体**：自动调用系统内置苹方（`PingFang SC`）。

### 3. 启动审片工作台

```bash
# 直接运行
python3 review_server.py --config ./config.json

# macOS 开机自启（LaunchAgent）
./scripts/install_launchagent.sh --config /path/to/config.json

# Windows 后台开机自启（无需桌面登录）+ 限制防火墙仅放行指定反代网关
powershell -ExecutionPolicy Bypass -File .\scripts\install_windows_task.ps1 `
  -PythonExe "C:\ContentCreator\.venv\Scripts\python.exe" `
  -ConfigPath "C:\ContentCreator\review.config.json" `
  -AllowedRemoteIPs @("192.0.2.1")
```

### 4. 常用 CLI

```bash
# 1) 从 NAS 只读拷贝素材至本地项目 footage/ 并校验 SHA-256
python3 -m creator_kit.ingest --project 2026-12-21_Daily_Vlog --camera luna --date 2026-12-21

# 2) 口播转写（生成 .srt 与词级时间戳 JSON）
python3 -m creator_kit.asr /path/to/clip.mp4

# 3) 自动化视频质检（响度 / 真峰值 / 黑场 / 静音 / 截图拼板）
python3 -m creator_kit.qc /path/to/rendered.mp4

# 3b) 白名单原子推送审阅包至 NAS 01_Review（跨 Windows/macOS，自动标准化 QC 路径与防覆盖）
python3 -m creator_kit.publish_review --project 2026-12-23_Demo --version v1 --ssh-host nas --remote-dir /path/to/Creator/01_Review

# 4) 定版交付：备份 NAS + 上传成片与 4:3/3:4 双封面至 Immich Creator_Out 相册
python3 -m creator_kit.publish_immich final_4k.mp4 cover_4x3.jpg cover_3x4.jpg \
  --album Creator_Out --nas-subfolder 2026/MyProject

# 5) 一键自动投草稿箱（macOS Codex Computer Use 操作真实 Chrome，专注 抖音/B站 双视频平台，绝不自动发布）
./scripts/creator-draft-upload --platform douyin --project 2026-12-23_Demo \
  --video final_4k.mp4 --cover-4x3 cover_4x3.jpg --cover-3x4 cover_3x4.jpg \
  --title "你的标题" --desc-file desc.txt --tags "标签1,标签2" \
  --screenshot-dir ./draft_verify

# 5b) 查看与更新 抖音 + B站 发布台账与每日 1 条排期推荐
python3 -m creator_kit.publish_ledger --server https://review.example.com list
python3 -m creator_kit.publish_ledger --server https://review.example.com set 2026-12-23_Demo --platform bilibili --status scheduled --at "2026-12-25 18:30"

# 6) 查看与调用可复用画面滤镜 / 人声去混响预设
python3 -m creator_kit.looks --list
python3 -m creator_kit.looks --build-vf sony_a7c2_nt --width 3840 --height 2160
python3 -m creator_kit.voice_fx --list
python3 -m creator_kit.voice_fx raw_voice.wav clean_voice.wav --preset luna_builtin_dereverb
```

---

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](./LICENSE)
