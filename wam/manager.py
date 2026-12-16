"""High level operations used by the command line: check, update, install, search, identify."""

from __future__ import annotations

import contextlib
import datetime as _dt
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from . import net
from .config import CHANNELS, Config
from .curseforge import (
    CurseForge,
    find_latest_file,
    latest_file_index,
    mod_url,
    module_names,
    required_dependencies,
)
from .errors import ConfigError, DistributionDenied, InstallError, WamError
from .game import resolve_install
from .github import GitHub, valid_repo
from .installer import install_zip, read_zip_folders, rmtree
from .inventory import Addon, build_inventory, match_addons
from .state import STATE_FILE, State, make_key, split_key
from .toc import read_addon, scan_addons

# Check results
OK = "ok"                # installed version is the latest
UPDATE = "update"        # a newer version exists
MAYBE = "maybe"          # installed version unknown / does not match latest -> treated as outdated
NOFILE = "nofile"        # no download for this game version
ERROR = "error"
UNTRACKED = "untracked"  # no known source

ConfirmFn = Callable[[list[str]], bool]


@dataclass
class UpdateInfo:
    addon: Addon
    source: str | None
    status: str
    installed: str | None
    latest: str | None = None
    message: str = ""
    mod: dict | None = None          # CurseForge project
    file_index: dict | None = None   # CurseForge latest file index
    repo: str | None = None          # GitHub owner/repo
    release: dict | None = None
    asset: dict | None = None

    @property
    def needs_update(self) -> bool:
        return self.status in (UPDATE, MAYBE)

    @property
    def source_label(self) -> str:
        if self.source == "curseforge":
            return f"cf:{self.addon.curse_id}"
        if self.source == "github":
            return f"gh:{self.repo or self.addon.github}"
        return "-"


@dataclass
class SearchHit:
    source: str
    ident: str
    name: str
    summary: str
    rank: int
    author: str = ""
    downloads: int | None = None
    stars: int | None = None
    updated: str = ""
    url: str = ""
    installed: bool = False


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def _norm_version(text: str) -> str:
    text = text.strip().lower().lstrip("#@ ")
    return re.sub(r"(?<![a-z0-9])v(?=\d)", "", text)


def version_in(local: str | None, candidates: list[str | None]) -> bool:
    """Does the installed version string appear in the latest release/file name?"""
    if not local:
        return False
    v = _norm_version(local)
    if not v:
        return False
    pattern = re.compile(r"(?<![0-9.])" + re.escape(v) + r"(?![0-9]|\.[0-9])")
    return any(c and pattern.search(_norm_version(c)) for c in candidates)


def _strip_zip(name: str | None) -> str | None:
    return name[:-4] if name and name.lower().endswith(".zip") else name


def _all_in(words: list[str], text: str | None) -> bool:
    low = (text or "").lower()
    return bool(words) and all(w in low for w in words)


_REPO = r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+"
_WOW_HINT = re.compile(r"wow|warcraft|azeroth|addon", re.I)


def _clean_repo(repo: str) -> str:
    return re.sub(r"\.git$", "", repo, flags=re.I)


def parse_spec(spec: str) -> tuple[str, str]:
    """Turn 'cf:123', 'cf:slug', 'gh:owner/repo' or a CurseForge/GitHub URL into (source, id)."""
    s = spec.strip()
    m = re.fullmatch(r"(?i)(?:cf|curse|curseforge):\s*([A-Za-z0-9_-]+)", s)
    if m:
        return "curseforge", m.group(1)
    m = re.fullmatch(rf"(?i)(?:gh|github):\s*({_REPO})", s)
    if m:
        return "github", _clean_repo(m.group(1))
    m = re.search(r"(?i)curseforge\.com/wow/addons/([A-Za-z0-9_-]+)", s)
    if m:
        return "curseforge", m.group(1)
    m = re.search(rf"(?i)github\.com/({_REPO})", s)
    if m:
        return "github", _clean_repo(m.group(1))
    if re.fullmatch(_REPO, s):
        return "github", _clean_repo(s)
    if re.fullmatch(r"[A-Za-z0-9_-]+", s):
        return "curseforge", s
    raise WamError(
        f"don't know how to install '{spec}'. Use cf:<id or slug>, gh:<owner>/<repo>, "
        "or a curseforge.com / github.com URL."
    )


class Manager:
    def __init__(self, cfg: Config, *, cf: CurseForge | None = None, gh: GitHub | None = None):
        self.cfg = cfg
        self.game = resolve_install(cfg.get("wow_path"), cfg.get("flavor"), cfg.get("game_version"))
        self.channel = str(cfg.get("channel") or "stable").lower()
        if self.channel not in CHANNELS:
            raise ConfigError(f"unknown channel '{self.channel}' (choose from: {', '.join(CHANNELS)})")
        self.prefer = str(cfg.get("prefer_source") or "curseforge").lower()
        self.keep_backups = bool(cfg.get("keep_backups"))
        key = cfg.get("curseforge_api_key")
        self.cf = cf if cf is not None else (CurseForge(key) if key else None)
        self.gh = gh if gh is not None else GitHub(cfg.get("github_token"))
        self.state = State(self.game.interface_dir / STATE_FILE)
        self._inventory: list[Addon] | None = None

    @property
    def expansion(self):
        return self.game.expansion

    # -- inventory ---------------------------------------------------------
    def inventory(self, refresh: bool = False) -> list[Addon]:
        if self._inventory is None or refresh:
            local = scan_addons(self.game.addons_dir, self.expansion.toc_suffixes)
            self._inventory = build_inventory(local, self.state)
        return self._inventory

    def find(self, names: list[str]) -> list[Addon]:
        inv = self.inventory()
        found: list[Addon] = []
        missing = []
        for name in names:
            matches = match_addons(inv, name)
            if not matches:
                missing.append(name)
            elif len(matches) > 1:
                options = ", ".join(a.name for a in matches[:8])
                raise WamError(f"'{name}' matches several addons: {options}. Be more specific.")
            elif matches[0] not in found:
                found.append(matches[0])
        if missing:
            raise WamError(f"not installed: {', '.join(missing)} (see 'wam list')")
        return found

    def source_for(self, addon: Addon) -> str | None:
        if addon.record_key:
            source, _ = split_key(addon.record_key)
            if source == "curseforge" and self.cf is None and addon.github:
                return "github"
            return source
        if addon.curse_id and addon.github:
            return "github" if self.prefer == "github" or self.cf is None else "curseforge"
        if addon.curse_id:
            return "curseforge"
        if addon.github:
            return "github"
        return None

    def _require_cf(self) -> CurseForge:
        if self.cf is None:
            raise ConfigError(
                "a CurseForge API key is required for this. Get one at https://console.curseforge.com/ "
                "and run: wam config --curseforge-key <key>"
            )
        return self.cf

    def _save_state(self) -> None:
        present = {p.name.lower() for p in self.game.addons_dir.iterdir()} if self.game.addons_dir.is_dir() else set()
        self.state.prune(present)
        self.state.save()
        self._inventory = None

    # -- checking ----------------------------------------------------------
    def check(self, addons: list[Addon]) -> list[UpdateInfo]:
        results: list[UpdateInfo] = []
        cf_list: list[Addon] = []
        gh_list: list[Addon] = []
        for addon in addons:
            source = self.source_for(addon)
            if source == "curseforge":
                cf_list.append(addon)
            elif source == "github":
                gh_list.append(addon)
            else:
                results.append(UpdateInfo(addon, None, UNTRACKED, addon.installed_version))
        if cf_list:
            cf_results, fallback = self._check_curseforge(cf_list)
            results.extend(cf_results)
            gh_list.extend(fallback)
        if gh_list:
            with ThreadPoolExecutor(max_workers=6) as pool:
                results.extend(pool.map(self._check_github, gh_list))
        results.sort(key=lambda r: r.addon.name.lower())
        return results

    def _check_curseforge(self, addons: list[Addon]) -> tuple[list[UpdateInfo], list[Addon]]:
        results: list[UpdateInfo] = []
        fallback: list[Addon] = []
        try:
            cf = self._require_cf()
            type_id = cf.version_type_id(self.expansion)
            mods = cf.get_mods([a.curse_id for a in addons])
        except WamError as exc:
            for addon in addons:
                if addon.github:
                    fallback.append(addon)
                else:
                    results.append(UpdateInfo(addon, "curseforge", ERROR, addon.installed_version, message=str(exc)))
            return results, fallback
        for addon in addons:
            info = self._evaluate_curseforge(addon, mods.get(int(addon.curse_id or 0)), type_id)
            if info.status in (NOFILE, ERROR) and addon.github:
                fallback.append(addon)
            else:
                results.append(info)
        return results, fallback

    def _evaluate_curseforge(self, addon: Addon, mod: dict | None, type_id: int) -> UpdateInfo:
        installed = addon.installed_version
        if mod is None:
            return UpdateInfo(addon, "curseforge", ERROR, installed, message=f"project {addon.curse_id} not found on CurseForge")
        index = latest_file_index(mod, type_id, self.channel)
        if index is None:
            return UpdateInfo(
                addon, "curseforge", NOFILE, installed,
                message=f"no {self.channel} file for {self.expansion.name}", mod=mod,
            )
        latest_file = find_latest_file(mod, index["fileId"]) or {}
        latest = latest_file.get("displayName") or _strip_zip(index.get("filename"))
        record = addon.record if addon.record_key == make_key("curseforge", addon.curse_id) else None
        if record and record.get("file_id"):
            status = UPDATE if int(index["fileId"]) > int(record["file_id"]) else OK
        else:
            status = OK if version_in(installed, [latest, index.get("filename")]) else MAYBE
        return UpdateInfo(addon, "curseforge", status, installed, latest, mod=mod, file_index=index)

    def _check_github(self, addon: Addon) -> UpdateInfo:
        repo = addon.github or ""
        installed = addon.installed_version
        try:
            release = self.gh.latest_release(repo, self.channel)
            if release is None:
                return UpdateInfo(addon, "github", NOFILE, installed, message=f"no releases in {repo}", repo=repo)
            asset = self.gh.pick_asset(release, self.expansion)
        except WamError as exc:
            return UpdateInfo(addon, "github", ERROR, installed, message=str(exc), repo=repo)
        tag = release.get("tag_name") or ""
        if asset is None:
            return UpdateInfo(
                addon, "github", NOFILE, installed, tag,
                message=f"release {tag} has no .zip for {self.expansion.name}", repo=repo,
            )
        record = addon.record if (addon.record_key or "").lower() == make_key("github", repo).lower() else None
        if record and record.get("tag"):
            status = OK if record["tag"] == tag else UPDATE
        else:
            status = OK if version_in(installed, [tag, release.get("name"), asset.get("name")]) else MAYBE
        return UpdateInfo(addon, "github", status, installed, tag, repo=repo, release=release, asset=asset)

    # -- installing --------------------------------------------------------
    def apply(self, info: UpdateInfo) -> list[str]:
        """Install the latest version found by check(). Returns notes for the user."""
        addon = info.addon
        if info.source == "curseforge" and info.mod and info.file_index:
            try:
                return self._install_curseforge(info.mod, info.file_index, addon=addon)
            except DistributionDenied:
                if not addon.github:
                    raise
                alt = self._check_github(addon)
                if alt.asset is None:
                    raise
                notes = [f"the CurseForge author does not allow third-party downloads; used GitHub {alt.repo}"]
                return notes + self._install_github(alt.repo or "", alt.release or {}, alt.asset, addon=addon)
        if info.source == "github" and info.release and info.asset:
            return self._install_github(info.repo or "", info.release, info.asset, addon=addon)
        raise WamError(f"{addon.name}: nothing to install ({info.message or info.status})")

    @contextlib.contextmanager
    def _workdir(self) -> Iterator[Path]:
        # Lives next to AddOns so the final move is a cheap rename on the same drive.
        base = self.game.interface_dir / ".wam-tmp"
        base.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="job-", dir=base))
        try:
            yield tmp
        finally:
            rmtree(tmp)
            with contextlib.suppress(OSError):
                base.rmdir()

    def _download_and_install(self, url: str, addon: Addon | None, confirm: ConfirmFn | None) -> list[str]:
        with self._workdir() as tmp:
            archive = tmp / "addon.zip"
            net.download(url, archive)
            prefix, folders = read_zip_folders(archive)
            if addon is not None:
                expected = {f.lower() for f in addon.folder_names}
                if not expected & {f.lower() for f in folders}:
                    raise InstallError(
                        f"{addon.name}: the download contains {', '.join(folders)}, which does not match "
                        f"the installed folder(s) {', '.join(addon.folder_names)}; not installing it"
                    )
            else:
                existing = [f for f in folders if (self.game.addons_dir / f).exists()]
                if existing and confirm is not None and not confirm(existing):
                    raise InstallError("installation cancelled")
            backup_dir = None
            if self.keep_backups:
                stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
                backup_dir = self.game.interface_dir / ".wam-backup" / f"{stamp}-{folders[0]}"
            install_zip(archive, self.game.addons_dir, folders, prefix, work_dir=tmp, backup_dir=backup_dir)
        return folders

    def _install_curseforge(self, mod: dict, index: dict, *, addon: Addon | None, confirm: ConfirmFn | None = None) -> list[str]:
        cf = self._require_cf()
        file = cf.get_file(mod["id"], index["fileId"])
        url = cf.download_url(mod["id"], file)
        if not url:
            raise DistributionDenied(
                f"{mod.get('name')}: the author does not allow downloads through third-party tools. "
                f"Download it manually from {mod_url(mod)}"
            )
        folders = self._download_and_install(url, addon, confirm)
        self.state.put(make_key("curseforge", mod["id"]), {
            "name": mod.get("name"),
            "folders": folders,
            "version": file.get("displayName") or _strip_zip(file.get("fileName")),
            "file_id": file.get("id"),
            "file_date": file.get("fileDate"),
            "url": mod_url(mod),
            "installed_at": _now(),
        })
        self._save_state()
        return self._dependency_notes(file)

    def _install_github(self, repo: str, release: dict, asset: dict, *, addon: Addon | None, confirm: ConfirmFn | None = None) -> list[str]:
        folders = self._download_and_install(asset["browser_download_url"], addon, confirm)
        name = addon.name if addon else self._title_of(folders) or repo.split("/")[-1]
        tag = release.get("tag_name")
        self.state.put(make_key("github", repo), {
            "name": name,
            "folders": folders,
            "version": tag,
            "tag": tag,
            "asset": asset.get("name"),
            "url": f"https://github.com/{repo}",
            "installed_at": _now(),
        })
        self._save_state()
        return []

    def _title_of(self, folders: list[str]) -> str | None:
        main = min(folders, key=len)
        local = read_addon(self.game.addons_dir / main, self.expansion.toc_suffixes)
        return local.title if local else None

    def _dependency_notes(self, file: dict) -> list[str]:
        dep_ids = required_dependencies(file)
        if not dep_ids or self.cf is None:
            return []
        installed = {a.curse_id for a in self.inventory(refresh=True) if a.curse_id}
        missing = [d for d in dep_ids if d not in installed]
        if not missing:
            return []
        try:
            names = {i: m.get("name") for i, m in self.cf.get_mods(missing).items()}
        except WamError:
            names = {}
        return [f"requires {names.get(d) or f'project {d}'}: install it with 'wam install cf:{d}'" for d in missing]

    def _installed(self, key: str, *, curse_id: int | None = None, github: str | None = None) -> Addon | None:
        for addon in self.inventory():
            if (addon.record_key or "").lower() == key.lower():
                return addon
            if curse_id and addon.curse_id == curse_id:
                return addon
            if github and addon.github and addon.github.lower() == github.lower():
                return addon
        return None

    def install(self, spec: str, confirm: ConfirmFn | None = None) -> tuple[str, str | None, list[str]]:
        """Install (or reinstall) an addon. Returns (name, version, notes)."""
        source, ident = parse_spec(spec)
        if source == "curseforge":
            cf = self._require_cf()
            mod = cf.get_mod(int(ident)) if ident.isdigit() else cf.get_mod_by_slug(ident)
            index = latest_file_index(mod, cf.version_type_id(self.expansion), self.channel)
            if index is None:
                raise WamError(f"{mod.get('name')} has no {self.channel} file for {self.expansion.name}")
            key = make_key("curseforge", mod["id"])
            addon = self._installed(key, curse_id=int(mod["id"]))
            notes = self._install_curseforge(mod, index, addon=addon, confirm=None if addon else confirm)
            return mod.get("name") or ident, self.state.records.get(key, {}).get("version"), notes

        repo = ident
        if not valid_repo(repo):
            raise WamError(f"invalid GitHub repository '{repo}'")
        release = self.gh.latest_release(repo, self.channel)
        if release is None:
            raise WamError(f"{repo} has no {'' if self.channel != 'stable' else 'stable '}GitHub releases")
        asset = self.gh.pick_asset(release, self.expansion)
        if asset is None:
            raise WamError(f"release {release.get('tag_name')} of {repo} has no .zip for {self.expansion.name}")
        key = make_key("github", repo)
        addon = self._installed(key, github=repo)
        notes = self._install_github(repo, release, asset, addon=addon, confirm=None if addon else confirm)
        record = self.state.records.get(key, {})
        return record.get("name") or repo, record.get("version"), notes

    # -- searching ---------------------------------------------------------
    def search_curseforge(self, query: str, where: str = "all", limit: int = 15, scan: int = 500) -> list[SearchHit]:
        cf = self._require_cf()
        type_id = cf.version_type_id(self.expansion)
        words = query.lower().split()
        mods: dict[int, dict] = {}
        if where in ("name", "all"):
            for mod in cf.search(query, type_id=type_id, page_size=50):
                mods.setdefault(int(mod["id"]), mod)
        if where in ("description", "all") and scan > 0:
            # The API only searches names, so scan the most popular addons' summaries.
            pages = range(0, min(scan, 10_000), 50)
            with ThreadPoolExecutor(max_workers=4) as pool:
                for page in pool.map(lambda i: cf.search(None, type_id=type_id, page_size=50, index=i), pages):
                    for mod in page:
                        if _all_in(words, mod.get("summary")):
                            mods.setdefault(int(mod["id"]), mod)

        installed = {a.curse_id for a in self.inventory() if a.curse_id}
        hits = []
        for mod in mods.values():
            name, summary, slug = mod.get("name") or "", mod.get("summary") or "", mod.get("slug") or ""
            q = query.lower().strip()
            if name.lower() == q:
                rank = 0
            elif name.lower().startswith(q):
                rank = 1
            elif _all_in(words, name) or _all_in(words, slug.replace("-", " ")):
                rank = 2
            elif _all_in(words, summary):
                rank = 3
            else:
                rank = 4
            if where == "name" and rank > 2:
                continue
            if where == "description" and not _all_in(words, summary):
                continue
            authors = mod.get("authors") or []
            hits.append(SearchHit(
                source="curseforge",
                ident=f"cf:{mod['id']}",
                name=name,
                summary=summary,
                rank=rank,
                author=authors[0].get("name", "") if authors else "",
                downloads=int(mod.get("downloadCount") or 0),
                updated=str(mod.get("dateModified") or "")[:10],
                url=mod_url(mod),
                installed=int(mod["id"]) in installed,
            ))
        hits.sort(key=lambda h: (h.rank, -(h.downloads or 0)))
        return hits[:limit]

    def search_github(self, query: str, where: str = "all", limit: int = 15) -> list[SearchHit]:
        words = query.lower().split()
        installed = {a.github.lower() for a in self.inventory() if a.github}
        hits = []
        for repo in self.gh.search_repositories(query, where):
            name = repo.get("name") or ""
            desc = repo.get("description") or ""
            topics = " ".join(repo.get("topics") or [])
            if not _WOW_HINT.search(f"{name} {desc} {topics}"):
                continue  # not a World of Warcraft project
            squashed = re.sub(r"[^a-z0-9]", "", name.lower())
            in_name = bool(words) and all(re.sub(r"[^a-z0-9]", "", w) in squashed for w in words)
            in_desc = _all_in(words, desc)
            in_topics = _all_in(words, topics)
            if where == "name" and not in_name:
                continue
            if where == "description" and not in_desc:
                continue
            if where == "all" and not (in_name or in_desc or in_topics):
                continue
            full = repo.get("full_name") or ""
            hits.append(SearchHit(
                source="github",
                ident=f"gh:{full}",
                name=name,
                summary=desc,
                rank=0 if in_name else 1 if in_desc else 2,
                author=(repo.get("owner") or {}).get("login", ""),
                stars=int(repo.get("stargazers_count") or 0),
                updated=str(repo.get("pushed_at") or "")[:10],
                url=repo.get("html_url") or "",
                installed=full.lower() in installed,
            ))
        hits.sort(key=lambda h: (h.rank, -(h.stars or 0)))
        return hits[:limit]

    # -- identifying / linking ----------------------------------------------
    def identify(self, addons: list[Addon], dry_run: bool = False) -> list[tuple[Addon, dict | None, list[str]]]:
        """Find CurseForge projects for addons without a known source.

        A project only matches if its latest files contain a folder with the addon's name.
        """
        cf = self._require_cf()
        type_id = cf.version_type_id(self.expansion)
        targets = [a for a in addons if a.key is None]
        untracked = {f.folder.lower(): f.folder for a in self.inventory() if a.key is None for f in a.folders}

        def lookup(addon: Addon) -> dict | None:
            folder = addon.main.folder.lower()
            for query in dict.fromkeys([addon.name, addon.main.folder]):
                try:
                    mods = cf.search(query, type_id=type_id, page_size=20)
                except WamError:
                    continue
                candidates = [m for m in mods if folder in module_names(m)]
                if candidates:
                    return max(candidates, key=lambda m: int(m.get("downloadCount") or 0))
            return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            found = list(pool.map(lookup, targets))

        results: list[tuple[Addon, dict | None, list[str]]] = []
        claimed: set[str] = set()
        for addon, mod in zip(targets, found):
            if mod is None:
                results.append((addon, None, []))
                continue
            names = module_names(mod) | {f.lower() for f in addon.folder_names}
            folders = [orig for low, orig in untracked.items() if low in names and low not in claimed]
            claimed.update(f.lower() for f in folders)
            results.append((addon, mod, folders))
            if folders and not dry_run:
                key = make_key("curseforge", mod["id"])
                existing = self.state.records.get(key)
                if existing:
                    existing["folders"] = sorted(set(existing.get("folders", [])) | set(folders), key=str.lower)
                else:
                    self.state.put(key, {
                        "name": mod.get("name"),
                        "folders": sorted(folders, key=str.lower),
                        "version": None,
                        "file_id": None,
                        "url": mod_url(mod),
                        "linked_at": _now(),
                    })
        if not dry_run:
            self._save_state()
        return results

    def link(self, folder: str, spec: str) -> tuple[Addon, str, str]:
        target = next(
            (a for a in self.inventory() if any(f.lower() == folder.lower() for f in a.folder_names)),
            None,
        )
        if target is None:
            raise WamError(f"there is no addon folder named '{folder}' in {self.game.addons_dir}")
        source, ident = parse_spec(spec)
        name = target.name
        if source == "curseforge":
            if self.cf is not None:
                mod = self.cf.get_mod(int(ident)) if ident.isdigit() else self.cf.get_mod_by_slug(ident)
                ident, name = str(mod["id"]), mod.get("name") or name
            elif not ident.isdigit():
                raise ConfigError("looking up a CurseForge slug needs an API key; use the numeric project ID instead")
        elif not valid_repo(ident):
            raise WamError(f"invalid GitHub repository '{ident}'")
        key = make_key(source, ident)
        self.state.put(key, {"name": name, "folders": target.folder_names, "version": None, "linked_at": _now()})
        self._save_state()
        return target, key, name

    def unlink(self, addons: list[Addon]) -> list[tuple[Addon, bool]]:
        out = []
        for addon in addons:
            if addon.record_key:
                self.state.remove(addon.record_key)
            out.append((addon, bool(addon.record_key)))
        self._save_state()
        return out
