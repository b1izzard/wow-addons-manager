"""Safe extraction of addon archives into Interface\\AddOns, with rollback on failure."""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
import time
import zipfile
from pathlib import Path

from .errors import InstallError

MAX_UNCOMPRESSED_BYTES = 1024 ** 3
# Characters that cannot appear in Windows file names.
_INVALID_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_SKIP_TOP = {"__macosx"}
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def long_path(path: Path) -> Path:
    """On Windows, use the \\\\?\\ prefix so paths longer than 260 characters work."""
    if os.name != "nt":
        return path
    text = os.path.abspath(str(path))
    if text.startswith("\\\\?\\"):
        return Path(text)
    if text.startswith("\\\\"):  # network share
        return Path("\\\\?\\UNC\\" + text[2:])
    return Path("\\\\?\\" + text)


def _member_parts(name: str) -> list[str] | None:
    """Split an archive member name into safe path parts.

    Raises InstallError for path traversal; returns None for entries to skip.
    """
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n):
        raise InstallError(f"unsafe path in archive: {name!r}")
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise InstallError(f"unsafe path in archive: {name!r}")
    if not parts or parts[0].lower() in _SKIP_TOP:
        return None
    for p in parts:
        if _INVALID_CHARS.search(p) or p != p.rstrip(" .") or p.split(".")[0].lower() in _RESERVED:
            return None  # cannot be created on Windows
    return parts


def _is_toc_for(filename: str, folder: str) -> bool:
    f, d = filename.lower(), folder.lower()
    if not f.endswith(".toc"):
        return False
    base = f[:-4]
    return base == d or base.startswith(d + "_") or base.startswith(d + "-")


def _addon_folders(entries: list[tuple[list[str], bool]], depth: int) -> set[str]:
    found = set()
    for parts, is_dir in entries:
        if not is_dir and len(parts) == depth + 2 and _is_toc_for(parts[depth + 1], parts[depth]):
            found.add(parts[depth])
    return found


def read_zip_folders(zip_path: Path) -> tuple[list[str], list[str]]:
    """Return (prefix, addon folders) of an addon archive.

    `prefix` is non-empty when the archive wraps the addon folders in one extra directory.
    """
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise InstallError("the downloaded file is not a valid zip archive") from None
    entries: list[tuple[list[str], bool]] = []
    total = 0
    with zf:
        for info in zf.infolist():
            parts = _member_parts(info.filename)
            if parts is None:
                continue
            total += info.file_size
            entries.append((parts, info.is_dir()))
    if total > MAX_UNCOMPRESSED_BYTES:
        raise InstallError("the archive is unexpectedly large; not extracting it")

    top = _addon_folders(entries, 0)
    if top:
        return [], sorted(top, key=str.lower)
    roots = {parts[0] for parts, _ in entries}
    if len(roots) == 1:
        inner = _addon_folders(entries, 1)
        if inner:
            return [roots.pop()], sorted(inner, key=str.lower)
    raise InstallError("the archive does not contain a World of Warcraft addon folder")


def _is_link(path: Path) -> bool:
    isjunction = getattr(os.path, "isjunction", None)
    return path.is_symlink() or bool(isjunction and isjunction(path))


def _move(src: Path, dst: Path) -> None:
    """Rename with a few retries: on Windows, virus scanners briefly lock new files."""
    for attempt in range(6):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.5 * (attempt + 1))


def _force_remove(func, path, _exc) -> None:
    try:
        os.chmod(path, stat.S_IWRITE)  # read-only files cannot be deleted on Windows
        func(path)
    except OSError:
        pass


def rmtree(path: Path) -> None:
    path = long_path(Path(path))
    if not os.path.lexists(path):
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_force_remove)
    else:
        shutil.rmtree(path, onerror=_force_remove)


def install_zip(
    zip_path: Path,
    addons_dir: Path,
    folders: list[str],
    prefix: list[str],
    *,
    work_dir: Path,
    backup_dir: Path | None = None,
) -> None:
    """Extract `folders` from the archive and swap them into `addons_dir`.

    The archive is first extracted to `work_dir` (which must be on the same drive as
    `addons_dir`), then existing folders are moved aside and the new ones moved in.
    If anything fails, the previous folders are put back.
    """
    addons_dir, work_dir = long_path(addons_dir), long_path(work_dir)
    backup_dir = long_path(backup_dir) if backup_dir else None
    addons_dir.mkdir(parents=True, exist_ok=True)
    for folder in folders:
        if _is_link(addons_dir / folder):
            raise InstallError(f"{addons_dir / folder} is a link (development checkout?); not replacing it")

    stage = work_dir / "stage"
    stage.mkdir(parents=True, exist_ok=True)
    wanted = set(folders)
    n = len(prefix)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                parts = _member_parts(info.filename)
                if parts is None or len(parts) <= n or parts[:n] != prefix:
                    continue
                rel = parts[n:]
                if rel[0] not in wanted:
                    continue
                target = stage.joinpath(*rel)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
    except (zipfile.BadZipFile, OSError) as exc:
        raise InstallError(f"extracting the archive failed: {exc}") from None

    backups = backup_dir or (work_dir / "previous")
    done: list[tuple[Path, Path | None]] = []
    try:
        for folder in folders:
            dest = addons_dir / folder
            backup = None
            if os.path.lexists(dest):
                backup = backups / folder
                backup.parent.mkdir(parents=True, exist_ok=True)
                _move(dest, backup)
            done.append((dest, backup))
            _move(stage / folder, dest)
    except OSError as exc:
        for dest, backup in reversed(done):
            try:
                if os.path.lexists(dest):
                    rmtree(dest)
                if backup is not None and os.path.lexists(backup):
                    _move(backup, dest)
            except OSError:
                pass
        raise InstallError(
            f"could not replace addon folders in {addons_dir}: {exc}. "
            "Close the game and any program using those files, then try again."
        ) from None
