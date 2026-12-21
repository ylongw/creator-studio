# A7C II S-Log3 还原与调色（跨平台）

支持 macOS（`prores_videotoolbox`）与 Windows / Linux（`prores_ks`）导出 10-bit 4:2:2 Rec.709 ProRes 422 中间片。

## 步骤

1. （可选，仅手持镜头）先按 [Gyroflow 预处理](../gyroflow/README.md) 生成 `*_gyroflow.mov`（视频范围，后续传 `--input-range limited`）。固定机位直接用相机原片并传 `--input-range full`。
2. 使用 OpenColorIO 生成 ACES 2.0 3D LUT：

```bash
uv run --no-project --python 3.13 --with opencolorio==2.6.0 --with numpy==2.5.5 \
  preprocess/slog3/build_luts.py "/path/to/project/luts"
```

3. 渲染 Rec.709 中间片：

```bash
python3 preprocess/slog3/render_709.py "/path/to/clip.mov" \
  --camera-original "/path/to/clip.MP4" --input-range full \
  --lut "/path/to/project/luts/SLog3Cine_ACES2_Warm_Rec709.cube" \
  --output "/path/to/clip_Rec709.mov"
```
