# 数码产品「一图流」参数对比 Live Photo 工作流（跨平台版）

适用范围：通过 **一手官网参数采集 → 核对建表 → Remotion 动效渲染 → 多帧 QC → Live Photo 封装** 产出 3:4 竖屏实况图（`1080×1440`，`30 fps`，`90 帧 / 3.0s`，第 75 帧静态封面）。

## 1. 标准目录结构

```text
10_Projects/YYYY-MM_<Topic>_Compare/
├── sources/
│   ├── specs.md              # 官网一手参数与国行口径脚注
│   └── images/               # 官网原始产品图（只读，禁用 AI 生成产品图）
├── remotion/                 # Node 20+ & Remotion 4 工程（Windows / macOS 通用）
├── output/                   # <slug>-3s.mp4 + cover-f75.png
├── qc/                       # 关键帧截图（0, 12, 24, 38, 52, 75）与 3×2 质检拼板
└── livephoto/vN/             # 封装产物（.heic + .mov + manifest.json）
```

## 2. Apple Mono 极简视觉与黄金 3 秒三幕编排

- **色彩 Token**：纯白画布 `#FFFFFF`；领先项 `#1D1D1F`（600）+ `#515154`；常规项 `#6E6E73`（400）+ `#86868B`；95% 黑白灰 + 5% 克制双信号色（优势 `#0071E3`、痛点 `#D93829`）。
- **双端字体栈**：`"PingFang SC", "Noto Sans SC", "Source Han Sans SC", "SF Pro Display", "Segoe UI", sans-serif` + `tabular-nums`。
- **三幕节奏**：
  1. `0–23 帧`：第 0 帧直接 3D 巨幕对撞展开（避免纯白空屏），Magic Move 归位（顶部标题不放价格数字防限流）。
  2. `17–58 帧`：4 段均衡对比 + 细线生长对比条与数字滚动。
  3. `44–64 帧`：高亮胶囊扫光 + 底部一句话选购结论条；第 66 帧后完全静止，确保第 75 帧封面锐利。
- **抖音/小红书适配**：默认静音导出方便手机端配热门 BGM；左右预留 `≥54 px` 安全边距。

## 3. Remotion 编码与渲染规范

- 遵循 `.agents/skills/` 中的 Remotion 最佳实践：用 `useCurrentFrame()` + `interpolate()` + `spring()` 驱动动画，禁用 CSS `transition` / `animation`。
- 渲染命令：
  ```bash
  npm run lint
  npx remotion render <CompositionId> ../output/<slug>-3s.mp4 --codec=h264 --crf=16 --pixel-format=yuv420p
  npx remotion still <CompositionId> ../output/cover-f75.png --frame=75
  ```
