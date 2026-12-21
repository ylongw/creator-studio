# Sony A7C II 素材预处理（Gyroflow，按需启用）

仅用于带 Sony RTMD 陀螺仪轨的 A7C II 手持原片增稳与滚动快门校正，生成 10-bit 4:2:2 ProRes 422 MOV；带机内防抖的运动相机（如 Insta360 Luna Ultra）或固定机位素材无需此步骤。

## 用法

```bash
python3 preprocess/gyroflow/stabilize.py \
  --out-dir "/path/to/project/footage/preprocessed/gyroflow" \
  "/path/to/camera/C0001.MP4"
```

- 跨平台支持通过环境变量 `GYROFLOW_BIN` 指定可执行文件，否则自动检索 `PATH`、macOS `/Applications/Gyroflow.app` 与 Windows `Program Files\Gyroflow\gyroflow.exe`。
- 默认使用动态裁切、`112%` 缩放上限、关闭水平锁定；校验帧率、帧数、时长、时间码与音轨与原片完全一致。
