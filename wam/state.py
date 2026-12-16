"""What wam installed: kept in Interface\\wam-state.json next to the AddOns folder."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .errors import WamError

STATE_FILE = "wam-state.json"
_SHORT = {"curseforge": "cf", "github": "gh"}


def make_key(source: str, ident: object) -> str:
    return f"{source}:{ident}"


def split_key(key: str) -> tuple[str, str]:
    source, _, ident = key.partition(":")
    return source, ident


def short_key(key: str) -> str:
    source, ident = split_key(key)
    return f"{_SHORT.get(source, source)}:{ident}"


class State:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.records: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise WamError(f"cannot read {self.path}: {exc}") from None
            records = data.get("addons") if isinstance(data, dict) else None
            if isinstance(records, dict):
                self.records = {k: v for k, v in records.items() if isinstance(v, dict)}

    def put(self, key: str, record: dict[str, Any]) -> None:
        """Store a record; folders it claims are taken away from other records."""
        claimed = {f.lower() for f in record.get("folders", [])}
        for other in list(self.records):
            if other == key:
                continue
            folders = self.records[other].get("folders", [])
            kept = [f for f in folders if f.lower() not in claimed]
            if len(kept) != len(folders):
                if kept:
                    self.records[other]["folders"] = kept
                else:
                    del self.records[other]
        self.records[key] = record

    def remove(self, key: str) -> None:
        self.records.pop(key, None)

    def prune(self, present_folders: set[str]) -> None:
        """Forget records whose folders were all deleted by the user."""
        for key in list(self.records):
            folders = self.records[key].get("folders", [])
            if not any(f.lower() in present_folders for f in folders):
                del self.records[key]

    def save(self) -> None:
        data = {"version": 1, "addons": dict(sorted(self.records.items()))}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
