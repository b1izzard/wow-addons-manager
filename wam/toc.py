"""Reading installed addon folders and their .toc metadata."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

# WoW UI escape sequences: colours, textures, atlases, hyperlinks, newlines.
_ESCAPES = re.compile(r"\|c[0-9a-fA-F]{8}|\|cn[A-Za-z0-9_]*:|\|r|\|T.*?\|t|\|A.*?\|a|\|H.*?\|h|\|h|\|n", re.S)
_GITHUB_URL = re.compile(
    r"(?<![\w.])(?:www\.)?github\.com[/:]([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)/([A-Za-z0-9_.-]+)",
    re.I,
)
REPO_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9_.-]+")
_NOT_OWNERS = {
    "sponsors", "orgs", "users", "settings", "marketplace", "topics", "features",
    "apps", "about", "login", "notifications", "explore", "collections",
}
# TOC keys that normally point at the addon's own home page / repository.
_LINK_KEY_HINTS = ("github", "repo", "source", "website", "url", "homepage", "project")


def clean_text(text: str) -> str:
    return " ".join(_ESCAPES.sub("", text or "").split())


def parse_toc(path: Path) -> dict[str, str]:
    """Return the `## Key: Value` metadata of a .toc file (keys lower-cased)."""
    meta: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return meta
    for line in text.splitlines():
        if not line.startswith("##"):
            continue
        key, sep, value = line[2:].partition(":")
        key = key.strip().lower()
        if sep and key:
            meta.setdefault(key, value.strip())
    return meta


def find_toc(folder: Path, suffixes: tuple[str, ...]) -> Path | None:
    """Pick the TOC the game client would load (client specific one first)."""
    try:
        tocs = {p.name.lower(): p for p in folder.iterdir() if p.suffix.lower() == ".toc" and p.is_file()}
    except OSError:
        return None
    base = folder.name.lower()
    for suffix in suffixes:
        for sep in ("_", "-"):
            hit = tocs.get(f"{base}{sep}{suffix.lower()}.toc")
            if hit:
                return hit
    if f"{base}.toc" in tocs:
        return tocs[f"{base}.toc"]
    for name in sorted(tocs):  # a TOC for another client still tells us the metadata
        if name.startswith(base + "_") or name.startswith(base + "-"):
            return tocs[name]
    return None


def github_repos_in(text: str) -> Iterator[str]:
    for m in _GITHUB_URL.finditer(text or ""):
        owner, repo = m.group(1), m.group(2)
        repo = re.sub(r"\.git$", "", repo, flags=re.I).rstrip(".")
        if owner.lower() in _NOT_OWNERS or not repo:
            continue
        yield f"{owner}/{repo}"


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def repo_matches_folder(repo: str, folder: str) -> bool:
    """Loose check that a repository name belongs to an addon folder name."""
    a, b = _squash(repo.split("/")[-1]), _squash(folder)
    if not a or not b:
        return False
    return a == b or (len(a) >= 4 and len(b) >= 4 and (a in b or b in a))


def _doc_files(folder: Path) -> list[Path]:
    try:
        return [
            p for p in sorted(folder.iterdir())
            if p.is_file() and p.name.lower().startswith(("readme", "changelog")) and p.stat().st_size < 1_000_000
        ]
    except OSError:
        return []


def detect_github(meta: dict[str, str], folder: Path) -> str | None:
    """Find the addon's GitHub repository in its TOC metadata or README/CHANGELOG."""
    for key, value in meta.items():
        trusted = any(h in key for h in _LINK_KEY_HINTS)
        for repo in github_repos_in(value):
            if trusted or repo_matches_folder(repo, folder.name):
                return repo
        if "github" in key and REPO_RE.fullmatch(value.strip()):
            return value.strip()
    for doc in _doc_files(folder):
        try:
            text = doc.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for repo in github_repos_in(text):
            if repo_matches_folder(repo, folder.name):
                return repo
    return None


@dataclass
class LocalAddon:
    """One folder inside Interface\\AddOns."""

    folder: str
    path: Path
    toc: Path
    title: str
    notes: str = ""
    version: str | None = None
    author: str = ""
    interfaces: list[int] = field(default_factory=list)
    curse_id: int | None = None
    wowi_id: str | None = None
    wago_id: str | None = None
    github: str | None = None
    deps: list[str] = field(default_factory=list)


def _clean_version(value: str | None) -> str | None:
    value = clean_text(value or "")
    if not value or "@" in value:  # unreplaced packager tokens such as @project-version@
        return None
    return value


def read_addon(folder: Path, suffixes: tuple[str, ...]) -> LocalAddon | None:
    toc = find_toc(folder, suffixes)
    if toc is None:
        return None
    meta = parse_toc(toc)
    curse = re.search(r"\d+", meta.get("x-curse-project-id", ""))
    deps: list[str] = []
    for key, value in meta.items():
        if key.startswith("dep") or key == "requireddeps":
            deps.extend(d.strip() for d in value.split(",") if d.strip())
    return LocalAddon(
        folder=folder.name,
        path=folder,
        toc=toc,
        title=clean_text(meta.get("title", "")) or folder.name,
        notes=clean_text(meta.get("notes", "")),
        version=_clean_version(meta.get("version")),
        author=clean_text(meta.get("author", "")),
        interfaces=[int(x) for x in re.findall(r"\d+", meta.get("interface", ""))],
        curse_id=int(curse.group()) if curse else None,
        wowi_id=meta.get("x-wowi-id") or None,
        wago_id=meta.get("x-wago-id") or None,
        github=detect_github(meta, folder),
        deps=deps,
    )


def scan_addons(addons_dir: Path, suffixes: tuple[str, ...]) -> list[LocalAddon]:
    if not addons_dir.is_dir():
        return []
    found = []
    for entry in sorted(addons_dir.iterdir(), key=lambda p: p.name.lower()):
        if entry.name.startswith(".") or entry.name.lower().startswith("blizzard_"):
            continue
        try:
            if not entry.is_dir():
                continue
        except OSError:
            continue
        addon = read_addon(entry, suffixes)
        if addon is not None:
            found.append(addon)
    return found
