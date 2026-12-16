"""Locating the World of Warcraft installation and working out which game version it runs."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigError


@dataclass(frozen=True)
class Expansion:
    key: str
    name: str
    major: int | None                 # first number of the client version; None = not detected by it
    cf_type_id: int                   # CurseForge gameVersionTypeId (fallback if lookup fails)
    toc_suffixes: tuple[str, ...]     # client specific TOC files, e.g. MyAddon_Mainline.toc
    packager_flavors: tuple[str, ...] # flavor names used in BigWigs packager release.json


EXPANSIONS = (
    Expansion("retail", "Retail", None, 517, ("Mainline",), ("mainline", "retail")),
    Expansion("vanilla", "Classic Era", 1, 67408, ("Vanilla", "Classic"), ("classic", "vanilla")),
    Expansion("tbc", "Burning Crusade Classic", 2, 73246, ("TBC", "BCC", "Classic"), ("bcc", "tbc")),
    Expansion("wrath", "Wrath of the Lich King Classic", 3, 73713, ("Wrath", "WOTLKC", "Classic"), ("wrath", "wotlkc")),
    Expansion("cata", "Cataclysm Classic", 4, 77522, ("Cata", "Classic"), ("cata",)),
    Expansion("mists", "Mists of Pandaria Classic", 5, 79434, ("Mists", "Classic"), ("mists", "mop")),
    # WoW Forever (code name Camelot). IDs and names as used by the BigWigs packager:
    # interface 16xxx, TOC suffix _Camelot, and it also reads _Mainline TOCs.
    Expansion("forever", "WoW Forever", None, 88568, ("Camelot", "Mainline"), ("forever", "camelot")),
)
EXPANSION_BY_KEY = {e.key: e for e in EXPANSIONS}
RETAIL = EXPANSION_BY_KEY["retail"]

# Sub folders of the WoW root, one per installed client.
FLAVOR_DIRS = {
    "retail": "_retail_",
    "ptr": "_ptr_",
    "xptr": "_xptr_",
    "beta": "_beta_",
    "classic": "_classic_",
    "classic_ptr": "_classic_ptr_",
    "classic_beta": "_classic_beta_",
    "classic_era": "_classic_era_",
    "classic_era_ptr": "_classic_era_ptr_",
    "anniversary": "_anniversary_",
    "forever": "_forever_",
}
# Used when the client version cannot be read from .build.info.
DEFAULT_EXPANSION = {
    "retail": "retail", "ptr": "retail", "xptr": "retail", "beta": "retail",
    "classic": "mists", "classic_ptr": "mists", "classic_beta": "mists",
    "classic_era": "vanilla", "classic_era_ptr": "vanilla",
    "anniversary": "tbc",
}
# Clients that always run one game type. Their version number cannot be used:
# Forever's interface is 16xxx, so its client version starts with 1 like Classic Era.
FIXED_EXPANSION = {"forever": "forever"}
# Battle.net product codes as they appear in .build.info.
PRODUCTS = {
    "retail": "wow", "ptr": "wowt", "xptr": "wowxptr", "beta": "wow_beta",
    "classic": "wow_classic", "classic_ptr": "wow_classic_ptr", "classic_beta": "wow_classic_beta",
    "classic_era": "wow_classic_era", "classic_era_ptr": "wow_classic_era_ptr",
    "anniversary": "wow_anniversary",
}


def expansion_for_major(major: int) -> Expansion:
    for exp in EXPANSIONS:
        if exp.major == major:
            return exp
    return RETAIL


def expansion_for_interface(interface: int) -> Expansion:
    """11507 -> Classic Era, 16001 -> Forever, 50500 -> MoP Classic, 110200 -> Retail, ..."""
    interface = int(interface)
    if 16000 <= interface < 20000:
        return EXPANSION_BY_KEY["forever"]
    return expansion_for_major(interface // 10000)


@dataclass
class GameInstall:
    root: Path | None
    flavor: str
    flavor_dir: Path
    addons_dir: Path
    expansion: Expansion
    expansion_source: str

    @property
    def interface_dir(self) -> Path:
        return self.addons_dir.parent


def _flavor_from_dirname(name: str) -> str | None:
    """'_retail_' -> 'retail'. Unknown client folders (new test or event clients) are accepted too."""
    if re.fullmatch(r"_[A-Za-z0-9_]*[A-Za-z0-9]_", name):
        return name.strip("_").lower()
    return None


def resolve_install(wow_path: str | None, flavor: str | None, game_version: str | None) -> GameInstall:
    flavor = (flavor or "retail").strip().strip("_").lower()
    if flavor not in FLAVOR_DIRS:
        raise ConfigError(f"unknown flavor '{flavor}' (choose from: {', '.join(FLAVOR_DIRS)})")

    path = Path(wow_path).expanduser() if wow_path else autodetect_root()
    if path is None:
        raise ConfigError(
            "World of Warcraft was not found. Tell wam where it is, e.g.:\n"
            '  wam config --wow-path "C:\\Program Files (x86)\\World of Warcraft"'
        )

    lname = path.name.lower()
    root: Path | None
    if lname == "addons":
        addons_dir, flavor_dir = path, path.parent.parent
    elif lname == "interface":
        addons_dir, flavor_dir = path / "AddOns", path.parent
    elif _flavor_from_dirname(path.name):
        addons_dir, flavor_dir = path / "Interface" / "AddOns", path
    else:
        flavor_dir = path / FLAVOR_DIRS[flavor]
        addons_dir = flavor_dir / "Interface" / "AddOns"
    flavor = _flavor_from_dirname(flavor_dir.name) or flavor
    root = flavor_dir.parent if _flavor_from_dirname(flavor_dir.name) else None

    if not addons_dir.is_dir() and not flavor_dir.is_dir():
        raise ConfigError(
            f"{flavor_dir} does not exist. Check the WoW path ('wam config --wow-path ...') "
            f"and the flavor ('wam config --flavor ...', currently '{flavor}')."
        )

    if game_version and game_version != "auto":
        exp = EXPANSION_BY_KEY.get(game_version)
        if exp is None:
            raise ConfigError(f"unknown game version '{game_version}' (choose from: {', '.join(EXPANSION_BY_KEY)})")
        source = "config"
    elif flavor in FIXED_EXPANSION:
        exp, source = EXPANSION_BY_KEY[FIXED_EXPANSION[flavor]], "client folder"
    else:
        major = detect_client_major(root, flavor_dir, flavor)
        if major is not None:
            exp, source = expansion_for_major(major), "client"
        else:
            exp, source = EXPANSION_BY_KEY[DEFAULT_EXPANSION.get(flavor, "retail")], "default for flavor"
    return GameInstall(root, flavor, flavor_dir, addons_dir, exp, source)


def detect_client_major(root: Path | None, flavor_dir: Path, flavor: str) -> int | None:
    """Read the installed client version from <root>/.build.info (written by Battle.net)."""
    if root is None:
        return None
    product = _read_flavor_product(flavor_dir) or PRODUCTS.get(flavor)
    try:
        lines = (root / ".build.info").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    if not lines or not product:
        return None
    header = [h.split("!")[0].strip().lower() for h in lines[0].split("|")]
    for line in lines[1:]:
        row = dict(zip(header, line.split("|")))
        if row.get("product", "").strip() == product:
            try:
                return int(row.get("version", "").split(".")[0])
            except ValueError:
                return None
    return None


def _read_flavor_product(flavor_dir: Path) -> str | None:
    try:
        lines = (flavor_dir / ".flavor.info").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    values = [ln.strip() for ln in lines[1:] if ln.strip()]
    return values[0] if values else None


def _registry_paths() -> list[Path]:
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return []
    found: list[Path] = []
    keys = (
        (r"SOFTWARE\WOW6432Node\Blizzard Entertainment\World of Warcraft", ("InstallPath", "GamePath")),
        (r"SOFTWARE\Blizzard Entertainment\World of Warcraft", ("InstallPath", "GamePath")),
        (r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\World of Warcraft", ("InstallLocation",)),
    )
    for subkey, names in keys:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey) as handle:
                for name in names:
                    try:
                        value, _ = winreg.QueryValueEx(handle, name)
                    except OSError:
                        continue
                    if value:
                        found.append(Path(str(value)))
        except OSError:
            continue
    return found


def _root_of(path: Path) -> Path:
    if path.suffix.lower() == ".exe":
        path = path.parent
    if _flavor_from_dirname(path.name):
        path = path.parent
    return path


def autodetect_root() -> Path | None:
    candidates = [_root_of(p) for p in _registry_paths()]
    if os.name == "nt":
        rels = (
            r"Program Files (x86)\World of Warcraft",
            r"Program Files\World of Warcraft",
            r"World of Warcraft",
            r"Games\World of Warcraft",
            r"Blizzard\World of Warcraft",
            r"Battle.net\World of Warcraft",
        )
        for drive in "CDEFGH":
            candidates.extend(Path(f"{drive}:\\") / rel for rel in rels)
    for cand in candidates:
        try:
            if cand.is_dir() and any((cand / d).is_dir() for d in FLAVOR_DIRS.values()):
                return cand
        except OSError:
            continue
    return None
