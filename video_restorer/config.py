from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .models import ProcessingOptions


APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VideoRestorer"
SETTINGS_FILE = APP_DIR / "settings.json"
HISTORY_FILE = APP_DIR / "history.sqlite3"


@dataclass
class RuntimeSettings:
    ffmpeg: str = ""
    ffprobe: str = ""
    python: str = ""
    cuda_deps: str = ""
    color_repo: str = ""
    color_model: str = ""
    codeformer_repo: str = ""
    codeformer_model: str = ""
    last_input_dir: str = ""
    last_output_dir: str = ""
    show_startup_guide: bool = True
    dark_mode: bool = False


def load_settings() -> tuple[ProcessingOptions, RuntimeSettings]:
    if not SETTINGS_FILE.exists():
        return ProcessingOptions(), RuntimeSettings()
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return (
            ProcessingOptions.from_dict(data.get("processing", {})),
            RuntimeSettings(**{
                key: value for key, value in data.get("runtime", {}).items()
                if key in RuntimeSettings.__dataclass_fields__
            }),
        )
    except (OSError, ValueError, TypeError):
        return ProcessingOptions(), RuntimeSettings()


def save_settings(options: ProcessingOptions, runtime: RuntimeSettings) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "schema": 1,
        "processing": options.to_dict(),
        "runtime": asdict(runtime),
    }
    temporary = SETTINGS_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(SETTINGS_FILE)

