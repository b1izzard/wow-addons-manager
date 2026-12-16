"""Client for the official CurseForge API (https://docs.curseforge.com/rest-api/).

An API key is required; get one at https://console.curseforge.com/.
"""

from __future__ import annotations

from typing import Any

from . import net
from .errors import CurseForgeError, HttpError, NetError
from .game import Expansion

API = "https://api.curseforge.com/v1"
WOW_GAME_ID = 1
SORT_POPULARITY = 2
RELEASE_TYPES = {1: "release", 2: "beta", 3: "alpha"}
CHANNEL_MAX_RELEASE_TYPE = {"stable": 1, "beta": 2, "alpha": 3}
REQUIRED_DEPENDENCY = 3

# Words in the names returned by /games/1/version-types, per expansion.
_VERSION_TYPE_WORDS = {
    "tbc": ("burning crusade",),
    "wrath": ("wrath", "lich king"),
    "cata": ("cataclysm",),
    "mists": ("pandaria", "mists"),
    "forever": ("forever", "camelot"),
}
_NOT_VANILLA = (
    "burning", "crusade", "tbc", "bcc", "wrath", "lich", "cata", "pandaria", "mists", "forever", "camelot",
    "titan",
)


def _version_type_matches(name: str, key: str) -> bool:
    n = name.lower()
    if key == "vanilla":
        return "classic" in n and not any(w in n for w in _NOT_VANILLA)
    return any(w in n for w in _VERSION_TYPE_WORDS.get(key, ()))


class CurseForge:
    def __init__(self, api_key: str):
        self.api_key = api_key.strip()
        self._version_types: list[dict] | None = None

    # -- low level -------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key, "Accept": "application/json"}

    def _call(self, path: str, *, params: dict | None = None, body: Any = None) -> Any:
        try:
            if body is not None:
                return net.get_json(API + path, method="POST", headers=self._headers(), json_body=body)
            return net.get_json(API + path, headers=self._headers(), params=params)
        except HttpError as exc:
            if exc.status in (401, 403) and "/download-url" not in path:
                raise CurseForgeError(
                    f"CurseForge refused the request (HTTP {exc.status}). Check the API key: "
                    "wam config --curseforge-key <key>",
                    exc.status,
                ) from None
            if exc.status == 404:
                raise CurseForgeError("not found on CurseForge", 404) from None
            raise CurseForgeError(f"CurseForge API error: {exc}", exc.status) from None

    # -- API -------------------------------------------------------------
    def version_type_id(self, exp: Expansion) -> int:
        """CurseForge's gameVersionTypeId for the expansion (e.g. 517 = Retail)."""
        if exp.key == "retail":
            return exp.cf_type_id
        if self._version_types is None:
            try:
                self._version_types = self._call(f"/games/{WOW_GAME_ID}/version-types").get("data") or []
            except (CurseForgeError, NetError):
                self._version_types = []
        ids = [int(vt["id"]) for vt in self._version_types if _version_type_matches(str(vt.get("name", "")), exp.key)]
        return max(ids) if ids else exp.cf_type_id

    def get_mod(self, mod_id: int) -> dict:
        return self._call(f"/mods/{int(mod_id)}")["data"]

    def get_mods(self, mod_ids) -> dict[int, dict]:
        ids = sorted({int(i) for i in mod_ids})
        out: dict[int, dict] = {}
        for start in range(0, len(ids), 100):
            data = self._call("/mods", body={"modIds": ids[start:start + 100]}).get("data") or []
            out.update({int(m["id"]): m for m in data})
        return out

    def get_mod_by_slug(self, slug: str) -> dict:
        for mod in self.search(None, slug=slug, page_size=20):
            if str(mod.get("slug", "")).lower() == slug.lower():
                return mod
        raise CurseForgeError(f"no CurseForge addon with slug '{slug}'", 404)

    def search(
        self,
        text: str | None,
        *,
        type_id: int | None = None,
        slug: str | None = None,
        page_size: int = 50,
        index: int = 0,
    ) -> list[dict]:
        params = {
            "gameId": WOW_GAME_ID,
            "searchFilter": text or None,
            "slug": slug,
            "gameVersionTypeId": type_id,
            "sortField": SORT_POPULARITY,
            "sortOrder": "desc",
            "pageSize": page_size,
            "index": index,
        }
        return self._call("/mods/search", params=params).get("data") or []

    def get_file(self, mod_id: int, file_id: int) -> dict:
        return self._call(f"/mods/{int(mod_id)}/files/{int(file_id)}")["data"]

    def download_url(self, mod_id: int, file: dict) -> str | None:
        """None when the author does not allow distribution through third-party tools."""
        if file.get("downloadUrl"):
            return file["downloadUrl"]
        try:
            data = self._call(f"/mods/{int(mod_id)}/files/{int(file['id'])}/download-url")
        except CurseForgeError:
            return None
        return data.get("data") or None


def latest_file_index(mod: dict, type_id: int, channel: str) -> dict | None:
    """Newest file of `mod` for the game version type within the release channel."""
    max_type = CHANNEL_MAX_RELEASE_TYPE.get(channel, 1)
    candidates = [
        f for f in mod.get("latestFilesIndexes") or []
        if f.get("gameVersionTypeId") == type_id and int(f.get("releaseType") or 1) <= max_type
    ]
    return max(candidates, key=lambda f: int(f["fileId"])) if candidates else None


def find_latest_file(mod: dict, file_id: int) -> dict | None:
    return next((f for f in mod.get("latestFiles") or [] if f.get("id") == file_id), None)


def module_names(mod: dict) -> set[str]:
    """Folder names contained in the mod's latest files."""
    return {
        str(m["name"]).lower()
        for f in mod.get("latestFiles") or []
        for m in f.get("modules") or []
        if m.get("name")
    }


def required_dependencies(file: dict) -> list[int]:
    return [int(d["modId"]) for d in file.get("dependencies") or [] if d.get("relationType") == REQUIRED_DEPENDENCY]


def mod_url(mod: dict) -> str:
    return (mod.get("links") or {}).get("websiteUrl") or f"https://www.curseforge.com/wow/addons/{mod.get('slug', mod.get('id'))}"
