from wam.game import EXPANSION_BY_KEY
from wam.toc import clean_text, detect_github, find_toc, parse_toc, read_addon, scan_addons

from .conftest import write_addon

RETAIL = EXPANSION_BY_KEY["retail"].toc_suffixes
MISTS = EXPANSION_BY_KEY["mists"].toc_suffixes


def test_parse_toc_bom_case_and_first_value_wins(tmp_path):
    toc = tmp_path / "A.toc"
    toc.write_bytes("﻿## Title: First\n## title: Second\n## X-Curse-Project-ID: 123\nfile.lua\n# comment\n".encode("utf-8"))
    meta = parse_toc(toc)
    assert meta["title"] == "First"
    assert meta["x-curse-project-id"] == "123"


def test_clean_text_strips_ui_escapes():
    assert clean_text("|cff00ff00Details!|r Damage |TInterface\\Icon:16|tMeter") == "Details! Damage Meter"
    assert clean_text("|cnIQUALITY:Name|r") == "Name"


def test_find_toc_prefers_client_specific(tmp_path):
    d = tmp_path / "Foo"
    d.mkdir()
    for name in ("Foo.toc", "Foo_Mainline.toc", "Foo_Mists.toc", "Foo-Vanilla.toc"):
        (d / name).write_text("## Title: x\n")
    assert find_toc(d, RETAIL).name == "Foo_Mainline.toc"
    assert find_toc(d, MISTS).name == "Foo_Mists.toc"
    assert find_toc(d, EXPANSION_BY_KEY["vanilla"].toc_suffixes).name == "Foo-Vanilla.toc"
    assert find_toc(d, EXPANSION_BY_KEY["cata"].toc_suffixes).name == "Foo.toc"


def test_find_toc_without_matching_name(tmp_path):
    d = tmp_path / "Foo"
    d.mkdir()
    (d / "Other.toc").write_text("## Title: x\n")
    assert find_toc(d, RETAIL) is None


def test_detect_github_from_toc_fields(tmp_path):
    d = tmp_path / "WeakAuras"
    d.mkdir()
    assert detect_github({"x-website": "https://github.com/WeakAuras/WeakAuras2"}, d) == "WeakAuras/WeakAuras2"
    assert detect_github({"x-github": "owner/repo"}, d) == "owner/repo"
    assert detect_github({"x-repository": "git@github.com:Owner/Repo.git"}, d) == "Owner/Repo"
    # gists and sponsor links are not repositories
    assert detect_github({"x-website": "https://gist.github.com/someone/abc"}, d) is None
    assert detect_github({"x-donate": "https://github.com/sponsors/someone"}, d) is None
    # an unrelated library mentioned in the notes is ignored
    assert detect_github({"notes": "uses github.com/someone/LibStub"}, d) is None


def test_detect_github_from_readme_only_when_related(tmp_path):
    d = tmp_path / "Details"
    d.mkdir()
    (d / "README.md").write_text("Libs: https://github.com/x/LibDeflate\nSource: https://github.com/Tercioo/Details-Damage-Meter\n")
    assert detect_github({}, d) == "Tercioo/Details-Damage-Meter"


def test_read_addon_and_scan(tmp_path):
    addons = tmp_path / "AddOns"
    write_addon(addons, "Good", "## Title: |cffff0000Good|r Addon\n## Version: @project-version@\n## X-Curse-Project-ID: 42\n## Dependencies: Lib, Other\n")
    write_addon(addons, "Blizzard_Thing")
    (addons / "NoToc").mkdir()
    (addons / ".wam-tmp").mkdir()
    found = scan_addons(addons, RETAIL)
    assert [a.folder for a in found] == ["Good"]
    good = read_addon(addons / "Good", RETAIL)
    assert good.title == "Good Addon"
    assert good.version is None
    assert good.curse_id == 42
    assert good.deps == ["Lib", "Other"]
