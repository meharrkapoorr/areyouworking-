"""Validated settings and local application paths."""

from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import tomllib

ROOT = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    if override := os.environ.get("LOCKIN_DATA_DIR"):
        return Path(override).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "LOCK IN"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "lock-in"


@dataclass(frozen=True)
class Settings:
    gaze_seconds: float = 15.0
    phone_seconds: float = 2.0
    recovery_seconds: float = 3.0
    alarm_volume: int = 35
    camera_fps: int = 15
    phone_confidence: float = 0.60
    away_alerts: bool = False
    webcam_preview: bool = False
    popup_alerts: bool = True
    audio_alerts: bool = True
    menu_bar: bool = False
    notifications: bool = False


LIMITS = {
    "gaze_seconds": (1.0, 180.0),
    "phone_seconds": (0.5, 30.0),
    "recovery_seconds": (0.5, 30.0),
    "alarm_volume": (0, 100),
    "camera_fps": (5, 30),
    "phone_confidence": (0.15, 0.99),
}


def load_settings(folder: Path) -> Settings:
    defaults = asdict(Settings())
    for path in (ROOT / "config.toml", folder / "settings.toml"):
        if not path.exists():
            continue
        with path.open("rb") as file:
            saved = tomllib.load(file)
        for key, default in defaults.items():
            if key not in saved:
                continue
            value = saved[key]
            if key in LIMITS:
                low, high = LIMITS[key]
                valid = (
                    type(value) in (int, float)
                    and low <= value <= high
                    and math.isfinite(value)
                    and (type(default) is float or type(value) is int)
                )
            else:
                valid = type(value) is bool
            if not valid:
                raise ValueError(f"{path.name} has an invalid value for {key}.")
            defaults[key] = value
    return Settings(**defaults)


def atomic_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(content)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def save_settings(folder: Path, settings: Settings) -> None:
    content = "".join(f"{key} = {json.dumps(value)}\n" for key, value in asdict(settings).items())
    atomic_text(folder / "settings.toml", content)
