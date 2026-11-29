"""Local settings with safe defaults and atomic persistence."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

LOGGER = logging.getLogger(__name__)
APP_DIRECTORY = "WarehouseNumbersFPS"


@dataclass(frozen=True)
class Settings:
    display_name: str = "Player"
    width: int = 1280
    height: int = 720
    fullscreen: bool = False
    mouse_sensitivity: float = 0.12


def settings_path() -> Path:
    """Return a per-user writable location without relying on the install path."""
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / APP_DIRECTORY / "settings.json"
    return Path.home() / ".config" / APP_DIRECTORY.lower() / "settings.json"


def _validated_settings(data: object) -> Settings:
    if not isinstance(data, dict):
        raise ValueError("Settings root must be a JSON object")
    defaults = Settings()
    name = data.get("display_name", defaults.display_name)
    width = data.get("width", defaults.width)
    height = data.get("height", defaults.height)
    fullscreen = data.get("fullscreen", defaults.fullscreen)
    sensitivity = data.get("mouse_sensitivity", defaults.mouse_sensitivity)
    if not isinstance(name, str) or not name.strip() or len(name) > 20:
        raise ValueError("Invalid display name")
    if type(width) is not int or not 640 <= width <= 3840:
        raise ValueError("Invalid window width")
    if type(height) is not int or not 480 <= height <= 2160:
        raise ValueError("Invalid window height")
    if type(fullscreen) is not bool:
        raise ValueError("Invalid fullscreen setting")
    if type(sensitivity) not in (float, int) or not 0.01 <= sensitivity <= 1.0:
        raise ValueError("Invalid mouse sensitivity")
    return Settings(name.strip(), width, height, fullscreen, float(sensitivity))


def load_settings(path: Path | None = None) -> Settings:
    target = path or settings_path()
    try:
        return _validated_settings(json.loads(target.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return Settings()
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
        LOGGER.warning("Could not load settings from %s; using defaults: %s", target, exc)
        return Settings()


def save_settings(settings: Settings, path: Path | None = None) -> None:
    target = path or settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(asdict(_validated_settings(asdict(settings))), ensure_ascii=False, indent=2)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.write("\n")
        temporary.replace(target)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
