# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH)
icon = root / "assets" / "VideoRestorer.ico"
pipeline_root = root.parent
pipeline_files = [
    "gpu_colorize_video.py",
    "colorize_video.py",
    "codeformer_video_gpu.py",
    "analyze_motion.py",
    "generate_music.py",
    "final_speed_gpu_filter.txt",
    "final_speed_video_only_filter.txt",
]
pipeline_data = [
    (str(pipeline_root / name), "resources/pipeline")
    for name in pipeline_files
    if (pipeline_root / name).exists()
]

a = Analysis(
    [str(root / "app.py")],
    pathex=[str(root)],
    binaries=[],
    datas=collect_data_files("ttkbootstrap") + pipeline_data,
    hiddenimports=[
        "sqlite3",
        "tkinter",
        "tkinter.ttk",
        "ttkbootstrap",
        "PIL.Image",
        "PIL.ImageDraw",
        "PIL.ImageFilter",
        "PIL.ImageOps",
        "PIL.ImageTk",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VideoRestorer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=str(icon) if icon.exists() else None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, name="VideoRestorer")

