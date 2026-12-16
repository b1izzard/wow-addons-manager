"""Grouping AddOns folders into addons (one download can contain several folders)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .state import State, make_key, short_key, split_key
from .toc import LocalAddon


@dataclass
class Addon:
    folders: list[LocalAddon]
    record_key: str | None = None          # key in wam-state.json, if wam knows this addon
    record: dict[str, Any] | None = None
    curse_id: int | None = None
    github: str | None = None              # "owner/repo"
    extra: list[LocalAddon] = field(default_factory=list)

    @property
    def main(self) -> LocalAddon:
        return min(self.folders, key=lambda f: (len(f.folder), f.folder.lower()))

    @property
    def name(self) -> str:
        return (self.record or {}).get("name") or self.main.title

    @property
    def installed_version(self) -> str | None:
        return (self.record or {}).get("version") or self.main.version

    @property
    def key(self) -> str | None:
        if self.record_key:
            return self.record_key
        if self.curse_id:
            return make_key("curseforge", self.curse_id)
        if self.github:
            return make_key("github", self.github)
        return None

    @property
    def label(self) -> str:
        return short_key(self.key) if self.key else "-"

    @property
    def folder_names(self) -> list[str]:
        return [f.folder for f in self.folders]


def _first(values):
    return next((v for v in values if v), None)


def _prefix(name: str) -> str:
    return re.split(r"[_\-.]", name, maxsplit=1)[0].lower()


def _parent_for(folder: LocalAddon, groups: list[Addon]) -> Addon | None:
    """Sub-modules like ElvUI_Options or DBM-Raids-X belong to their main addon."""
    low = folder.folder.lower()
    deps = {d.lower() for d in folder.deps}
    for group in groups:
        for member in group.folders:
            m = member.folder.lower()
            if low.startswith(m + "_") or low.startswith(m + "-"):
                return group
            if m in deps and _prefix(m) == _prefix(low):
                return group
    return None


def build_inventory(local: list[LocalAddon], state: State) -> list[Addon]:
    by_name = {a.folder.lower(): a for a in local}
    used: set[str] = set()
    groups: list[Addon] = []

    # 1. Addons installed or linked by wam.
    for key, record in state.records.items():
        present = []
        for name in record.get("folders", []):
            la = by_name.get(name.lower())
            if la is not None and name.lower() not in used:
                present.append(la)
                used.add(name.lower())
        if not present:
            continue
        source, ident = split_key(key)
        addon = Addon(present, record_key=key, record=record)
        addon.curse_id = int(ident) if source == "curseforge" and ident.isdigit() else _first(p.curse_id for p in present)
        addon.github = ident if source == "github" else _first(p.github for p in present)
        groups.append(addon)

    # 2. Folders whose TOC names a CurseForge project.
    by_project: dict[int, list[LocalAddon]] = {}
    for la in local:
        if la.folder.lower() not in used and la.curse_id:
            by_project.setdefault(la.curse_id, []).append(la)
    for project_id, members in by_project.items():
        used.update(m.folder.lower() for m in members)
        groups.append(Addon(members, curse_id=project_id, github=_first(m.github for m in members)))

    # 3. Folders that reference a GitHub repository.
    by_repo: dict[str, list[LocalAddon]] = {}
    for la in local:
        if la.folder.lower() not in used and la.github:
            by_repo.setdefault(la.github.lower(), []).append(la)
    for members in by_repo.values():
        used.update(m.folder.lower() for m in members)
        groups.append(Addon(members, github=members[0].github))

    # 4. Everything else: attach sub-modules to their parent, the rest stays on its own.
    rest = sorted((la for la in local if la.folder.lower() not in used), key=lambda la: (len(la.folder), la.folder.lower()))
    for la in rest:
        parent = _parent_for(la, groups)
        if parent is not None:
            parent.folders.append(la)
        else:
            groups.append(Addon([la]))

    for group in groups:
        group.folders.sort(key=lambda f: f.folder.lower())
    groups.sort(key=lambda g: g.name.lower())
    return groups


def match_addons(addons: list[Addon], query: str) -> list[Addon]:
    """Find addons by name, folder name or source id (exact matches win)."""
    q = query.strip().lower()

    def ids(a: Addon) -> set[str]:
        out = {a.name.lower(), *(f.lower() for f in a.folder_names)}
        if a.key:
            out.update({a.key.lower(), short_key(a.key).lower()})
        return out

    exact = [a for a in addons if q in ids(a)]
    if exact:
        return exact
    return [a for a in addons if q in a.name.lower() or any(q in f.lower() for f in a.folder_names)]
