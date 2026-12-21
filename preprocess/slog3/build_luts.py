#!/usr/bin/env python3
"""Bake the OCIO Sony S-Log3 / S-Gamut3.Cine transforms for FFmpeg."""

import argparse
from pathlib import Path

import numpy as np
import PyOpenColorIO as ocio


CONFIG = "studio-config-v4.0.0_aces-v2.0_ocio-v2.5"
INPUT = "S-Log3 S-Gamut3.Cine"
WORKING = "ACEScg"
DISPLAY = "Rec.1886 Rec.709 - Display"
VIEW = "ACES 2.0 - SDR 100 nits (Rec.709)"
LATTICE_SIZE = 65
ACESCG_LUMA = np.array([0.27222872, 0.67408177, 0.05368952], dtype=np.float32)


def display_processor(config, source):
    transform = ocio.DisplayViewTransform(src=source, display=DISPLAY, view=VIEW)
    return config.getProcessor(transform).getDefaultCPUProcessor()


def grade(rgb):
    """Slightly lift exposure, warm midtones and protect near-white surfaces."""
    rgb *= 2 ** 0.25
    luma = rgb @ ACESCG_LUMA
    stops = np.log2(np.maximum(luma, 1e-6) / 0.18)
    weight = np.exp(-0.5 * (stops / 1.65) ** 2)[:, None]
    grey = luma[:, None]
    rgb[:] = grey + (rgb - grey) * (1.0 + 0.10 * weight)
    rgb *= 1.0 + weight * np.array([0.042, 0.004, -0.042], dtype=np.float32)


def write_cube(path, rgb):
    with path.open("w", encoding="ascii") as file:
        file.write(f'TITLE "{path.stem}"\nLUT_3D_SIZE {LATTICE_SIZE}\n')
        np.savetxt(file, np.clip(rgb, 0, 1), fmt="%.8f")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    config = ocio.Config.CreateFromBuiltinConfig(CONFIG)
    axis = np.linspace(0, 1, LATTICE_SIZE, dtype=np.float32)
    blue, green, red = np.meshgrid(axis, axis, axis, indexing="ij")
    grid = np.stack((red, green, blue), axis=-1).reshape(-1, 3)

    baseline = grid.copy()
    display_processor(config, INPUT).applyRGB(baseline)
    write_cube(args.out_dir / "SLog3Cine_ACES2_Rec709.cube", baseline)

    to_working = config.getProcessor(INPUT, WORKING).getDefaultCPUProcessor()
    to_working.applyRGB(grid)
    grade(grid)
    display_processor(config, WORKING).applyRGB(grid)
    write_cube(args.out_dir / "SLog3Cine_ACES2_Warm_Rec709.cube", grid)


if __name__ == "__main__":
    main()
