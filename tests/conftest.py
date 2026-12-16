from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from wam import net
from wam.config import Config
from wam.github import pick_by_name, pick_from_manifest


def make_zip(path: Path, files: dict[str, str]) -> Path:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    path.write_bytes(buf.getvalue())
    return path


def write_addon(addons: Path, folder: str, toc: str = "", files: dict[str, str] | None = None, toc_name: str | None = None) -> Path:
    d = addons / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / (toc_name or f"{folder}.toc")).write_text(toc or f"## Title: {folder}\n", encoding="utf-8")
    for name, content in (files or {}).items():
        (d / name).write_text(content, encoding="utf-8")
    return d


@pytest.fixture
def wow(tmp_path, monkeypatch):
    """A fake WoW install: <tmp>/World of Warcraft/_retail_/Interface/AddOns."""
    root = tmp_path / "World of Warcraft"
    addons = root / "_retail_" / "Interface" / "AddOns"
    addons.mkdir(parents=True)
    monkeypatch.setenv("WAM_CONFIG", str(tmp_path / "config" / "config.json"))
    for var in ("CURSEFORGE_API_KEY", "CF_API_KEY", "GITHUB_TOKEN", "GH_TOKEN", "WAM_WOW_PATH", "WAM_FLAVOR"):
        monkeypatch.delenv(var, raising=False)
    return root


@pytest.fixture
def cfg(wow):
    c = Config()
    c.overrides = {"wow_path": str(wow)}
    return c


@pytest.fixture
def downloads(monkeypatch):
    """Map download URLs to local files instead of hitting the network."""
    table: dict[str, Path] = {}

    def fake_download(url, dest, **_kw):
        src = table[url]
        dest.write_bytes(src.read_bytes())
        return src.stat().st_size

    monkeypatch.setattr(net, "download", fake_download)
    return table


class FakeCurseForge:
    def __init__(self):
        self.mods: dict[int, dict] = {}
        self.files: dict[int, dict] = {}
        self.search_results: list[dict] = []

    def add(self, mod_id, name, file_id, filename, *, folders, type_id=517, url="https://cdn/x.zip", release_type=1, summary=""):
        file = {
            "id": file_id, "displayName": filename[:-4], "fileName": filename, "downloadUrl": url,
            "modules": [{"name": f} for f in folders], "dependencies": [],
        }
        self.files[file_id] = file
        self.mods[mod_id] = {
            "id": mod_id, "name": name, "slug": name.lower().replace(" ", "-"), "summary": summary,
            "downloadCount": 1000, "authors": [{"name": "someone"}], "dateModified": "2026-12-01T00:00:00Z",
            "links": {"websiteUrl": f"https://www.curseforge.com/wow/addons/{name.lower()}"},
            "latestFilesIndexes": [{"fileId": file_id, "filename": filename, "releaseType": release_type, "gameVersionTypeId": type_id}],
            "latestFiles": [file],
        }
        return self.mods[mod_id]

    def version_type_id(self, exp):
        return exp.cf_type_id

    def get_mods(self, ids):
        return {int(i): self.mods[int(i)] for i in ids if int(i) in self.mods}

    def get_mod(self, mod_id):
        return self.mods[int(mod_id)]

    def get_mod_by_slug(self, slug):
        return next(m for m in self.mods.values() if m["slug"] == slug)

    def get_file(self, mod_id, file_id):
        return self.files[file_id]

    def download_url(self, mod_id, file):
        return file.get("downloadUrl")

    def search(self, text, *, type_id=None, slug=None, page_size=50, index=0):
        if index:
            return []
        if text is None:
            return list(self.mods.values())
        return [m for m in self.mods.values() if text.lower() in m["name"].lower()] + self.search_results


class FakeGitHub:
    def __init__(self):
        self.releases: dict[str, dict] = {}
        self.manifests: dict[str, dict] = {}

    def add(self, repo, tag, assets):
        self.releases[repo.lower()] = {
            "tag_name": tag, "name": tag,
            "assets": [{"name": a, "browser_download_url": f"https://github.com/{repo}/releases/download/{tag}/{a}"} for a in assets],
        }

    def latest_release(self, repo, channel="stable"):
        return self.releases.get(repo.lower())

    def pick_asset(self, release, exp):
        manifest = self.manifests.get(release["tag_name"])
        return pick_from_manifest(manifest, release["assets"], exp) if manifest else pick_by_name(release["assets"], exp)

    def search_repositories(self, query, where="all"):
        return []
