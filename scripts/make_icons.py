#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 icon_source.png（1024x1024 透明底蓝紫信封图标源图）生成飞牛应用图标。

    python scripts/make_icons.py

需要系统 PATH 中有 ffmpeg（或通过环境变量 FFMPEG 指定可执行文件路径）。
产物：fpk/ICON.PNG、fpk/ICON_256.PNG、fpk/ui/images/icon_64.png、fpk/ui/images/icon_256.png。
源图由 scripts/icon_source.svg 栅格化而来（见 README「图标」一节）。
"""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "scripts"
SOURCE = HERE / "icon_source.png"
FPK = ROOT / "fpk"


def main() -> None:
    if not SOURCE.is_file():
        raise SystemExit(f"缺少源图: {SOURCE}")
    ffmpeg = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("未找到 ffmpeg，请先安装、加入 PATH，或设置环境变量 FFMPEG")
    targets = [
        (FPK / "ICON.PNG", 64),
        (FPK / "ICON_256.PNG", 256),
        (FPK / "ui" / "images" / "icon_64.png", 64),
        (FPK / "ui" / "images" / "icon_256.png", 256),
    ]
    for path, size in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-i", str(SOURCE),
             "-vf", f"scale={size}:{size}:flags=lanczos", "-frames:v", "1", str(path)],
            check=True,
        )
        print(f"{path.relative_to(ROOT)}  {size}x{size}  {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()