"""Client for GitHub releases (addons that publish packaged zips as release assets)."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import net
from .errors import GitHubError, HttpError, NetError
from .game import Expansion, expansion_for_interface
from .toc import REPO_RE

API = "https://api.github.com"

# Words in asset file names that mark a build for one specific client.
_FLAVOR_TOKENS = {
    "retail": {"mainline", "retail"},
    "vanilla": {"vanilla", "era", "classicera"},
    "tbc": {"tbc", "bcc", "bc"},
    "wrath": {"wrath", "wotlk", "wotlkc"},
    "cata": {"cata", "cataclysm"},
    "mists": {"mists", "mop", "pandaria"},
    "forever": {"forever", "camelot"},
}
_ALL_FLAVOR_TOKENS = set().union(*_FLAVOR_TOKENS.values())


def valid_repo(repo: str) -> bool:
    return bool(REPO_RE.fullmatch(repo or ""))


class GitHub:
    def __init__(self, token: str | None = None):
        self.token = (token or "").strip() or None

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _get(self, path: str, params: dict | None = None) -> Any:
        try:
            return net.get_json(API + path, headers=self._headers(), params=params)
        except HttpError as exc:
            limited = exc.headers.get("x-ratelimit-remaining") == "0" or "rate limit" in exc.message.lower()
            if exc.status in (403, 429) and limited:
                hint = "" if self.token else " - set a token to raise the limit: wam config --github-token <token>"
                raise GitHubError("GitHub API rate limit exceeded" + hint, exc.status) from None
            if exc.status == 401:
                raise GitHubError("GitHub rejected the token (HTTP 401)", 401) from None
            if exc.status == 404:
                raise GitHubError("not found on GitHub", 404) from None
            raise GitHubError(f"GitHub API error: {exc}", exc.status) from None

    def latest_release(self, repo: str, channel: str = "stable") -> dict | None:
        if not valid_repo(repo):
            raise GitHubError(f"invalid GitHub repository '{repo}' (expected owner/name)")
        if channel == "stable":
            try:
                return self._get(f"/repos/{repo}/releases/latest")
            except GitHubError as exc:
                if exc.status == 404:  # no (non-prerelease) release, or no such repo
                    return None
                raise
        for release in self._get(f"/repos/{repo}/releases", {"per_page": 10}) or []:
            if not release.get("draft"):
                return release
        return None

    def pick_asset(self, release: dict, exp: Expansion) -> dict | None:
        """Choose the zip built for the game client `exp`."""
        assets = release.get("assets") or []
        manifest = next((a for a in assets if str(a.get("name", "")).lower() == "release.json"), None)
        if manifest is not None:
            try:
                data = net.get_json(manifest["browser_download_url"])  # no auth header for downloads
            except NetError:
                data = None
            chosen = pick_from_manifest(data, assets, exp)
            if chosen is not None:
                return chosen
        return pick_by_name(assets, exp)

    def search_repositories(self, query: str, where: str = "all") -> list[dict]:
        """Repositories matching `query`, from a plain search plus WoW-specific ones.

        A plain search for a common word ("bags") is dominated by unrelated projects,
        so the same words are also searched together with "warcraft" and "wow".
        The caller filters the merged list for relevance.
        """
        fields = {"name": "name", "description": "description", "all": "name,description,topics"}[where]
        queries = [
            f"{query} in:{fields} archived:false",
            f"{query} warcraft in:name,description,topics archived:false",
            f"{query} wow in:name,description,topics archived:false",
        ]
        with ThreadPoolExecutor(max_workers=3) as pool:
            pages = list(pool.map(lambda q: self._get("/search/repositories", {"q": q, "per_page": 100}), queries))
        seen: set[str] = set()
        merged = []
        for page in pages:
            for repo in (page or {}).get("items") or []:
                full = str(repo.get("full_name", "")).lower()
                if full and full not in seen:
                    seen.add(full)
                    merged.append(repo)
        return merged


def _manifest_matches(metadata: Any, exp: Expansion) -> bool:
    for entry in metadata if isinstance(metadata, list) else []:
        if not isinstance(entry, dict):
            continue
        flavor = str(entry.get("flavor") or "").lower()
        if flavor:
            # Trust the flavor name: other clients (e.g. "titan") reuse
            # interface numbers of the classic expansions.
            if flavor in exp.packager_flavors:
                return True
            continue
        interfaces = entry.get("interface")
        for value in interfaces if isinstance(interfaces, list) else [interfaces]:
            try:
                if expansion_for_interface(int(value)).key == exp.key:
                    return True
            except (TypeError, ValueError):
                continue
    return False


def pick_from_manifest(data: Any, assets: list[dict], exp: Expansion) -> dict | None:
    """Use the release.json written by the BigWigs packager to find the right zip."""
    if not isinstance(data, dict):
        return None
    by_name = {a.get("name"): a for a in assets}
    best: tuple[int, dict] | None = None
    for entry in data.get("releases") or []:
        if not isinstance(entry, dict) or not _manifest_matches(entry.get("metadata"), exp):
            continue
        asset = by_name.get(entry.get("filename"))
        if asset is None:
            continue
        rank = 1 if entry.get("nolib") else 0
        if best is None or rank < best[0]:
            best = (rank, asset)
    return best[1] if best else None


def _asset_score(name: str, exp: Expansion) -> int:
    tokens = set(re.split(r"[^a-z0-9]+", name.lower()[:-4]))
    own = _FLAVOR_TOKENS[exp.key]
    if tokens & own:
        score = 0
    elif tokens & (_ALL_FLAVOR_TOKENS - own):
        score = 100  # built for another client
    elif "classic" in tokens:
        # Forever belongs to the modern client family, not to Classic.
        score = 100 if exp.key in ("retail", "forever") else 1
    else:
        score = 2  # generic build (often contains TOCs for every client)
    if "nolib" in tokens:
        score += 10
    return score


def pick_by_name(assets: list[dict], exp: Expansion) -> dict | None:
    zips = [a for a in assets if str(a.get("name", "")).lower().endswith(".zip")]
    if not zips:
        return None
    best = min(zips, key=lambda a: _asset_score(a["name"], exp))
    return best if _asset_score(best["name"], exp) < 100 else None
