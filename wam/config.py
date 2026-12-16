"""User configuration stored as JSON (%APPDATA%\\wam\\config.json on Windows)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .errors import ConfigError

CHANNELS = ("stable", "beta", "alpha")
SOURCES = ("curseforge", "github")

DEFAULTS: dict[str, Any] = {
    "wow_path": None,          # WoW root, a _flavor_ folder, Interface or Interface\AddOns
    "flavor": "retail",        # which _flavor_ folder below the WoW root to manage
    "game_version": None,      # expansion override (retail, vanilla, tbc, wrath, cata, mists, forever); None = auto
    "channel": "stable",       # stable / beta / alpha releases
    "prefer_source": "curseforge",
    "keep_backups": False,
    "curseforge_api_key": None,
    "github_token": None,
}

# Settings that can be shown/changed with `wam config`, in display order.
SETTABLE = (
    "wow_path",
    "flavor",
    "game_version",
    "channel",
    "prefer_source",
    "keep_backups",
    "curseforge_api_key",
    "github_token",
)
SECRETS = ("curseforge_api_key", "github_token")

ENV_OVERRIDES: dict[str, tuple[str, ...]] = {
    "wow_path": ("WAM_WOW_PATH",),
    "flavor": ("WAM_FLAVOR",),
    "curseforge_api_key": ("CURSEFORGE_API_KEY", "CF_API_KEY"),
    "github_token": ("GITHUB_TOKEN", "GH_TOKEN"),
}


def config_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "wam"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "wam"


def config_path() -> Path:
    env = os.environ.get("WAM_CONFIG")
    return Path(env) if env else config_dir() / "config.json"


class Config:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else config_path()
        self.stored: dict[str, Any] = {}
        self.overrides: dict[str, Any] = {}  # from command line options
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ConfigError(f"cannot read config file {self.path}: {exc}") from None
            if not isinstance(data, dict):
                raise ConfigError(f"config file {self.path} is not a JSON object")
            self.stored = data

    def get(self, key: str) -> Any:
        value, _ = self.lookup(key)
        return value

    def lookup(self, key: str) -> tuple[Any, str]:
        """Return (value, where it came from)."""
        if self.overrides.get(key) is not None:
            return self.overrides[key], "command line"
        for env in ENV_OVERRIDES.get(key, ()):
            if os.environ.get(env):
                return os.environ[env], f"env {env}"
        if self.stored.get(key) is not None:
            return self.stored[key], "config"
        return DEFAULTS.get(key), "default"

    def set(self, key: str, value: Any) -> None:
        if key not in DEFAULTS:
            raise ConfigError(f"unknown setting '{key}'")
        if value is None:
            self.stored.pop(key, None)
        else:
            self.stored[key] = value

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.stored, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
