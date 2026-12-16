import json

import pytest

from wam.errors import WamError
from wam.manager import MAYBE, NOFILE, OK, UNTRACKED, UPDATE, Manager, parse_spec, version_in

from .conftest import FakeCurseForge, FakeGitHub, make_zip, write_addon


def addons_dir(wow):
    return wow / "_retail_" / "Interface" / "AddOns"


@pytest.fixture
def fakes():
    return FakeCurseForge(), FakeGitHub()


def manager(cfg, fakes):
    cf, gh = fakes
    return Manager(cfg, cf=cf, gh=gh)


def by_name(infos):
    return {i.addon.name: i for i in infos}


# -- pure helpers ---------------------------------------------------------------
@pytest.mark.parametrize("local, names, expected", [
    ("1.2.3", ["MyAddon-1.2.3.zip"], True),
    ("v1.2.3", ["MyAddon-1.2.3"], True),
    ("1.2.3", ["MyAddon-v1.2.3.zip"], True),
    ("1.2", ["MyAddon-1.2.3.zip"], False),
    ("1.2.3", ["MyAddon-11.2.3.zip"], False),
    ("11.0.25", ["11.0.25"], True),
    (None, ["x"], False),
])
def test_version_in(local, names, expected):
    assert version_in(local, names) is expected


@pytest.mark.parametrize("spec, expected", [
    ("cf:61284", ("curseforge", "61284")),
    ("curseforge:details", ("curseforge", "details")),
    ("details", ("curseforge", "details")),
    ("12345", ("curseforge", "12345")),
    ("gh:WeakAuras/WeakAuras2", ("github", "WeakAuras/WeakAuras2")),
    ("WeakAuras/WeakAuras2", ("github", "WeakAuras/WeakAuras2")),
    ("https://github.com/WeakAuras/WeakAuras2.git", ("github", "WeakAuras/WeakAuras2")),
    ("https://github.com/o/r/releases/tag/v1", ("github", "o/r")),
    ("https://www.curseforge.com/wow/addons/details", ("curseforge", "details")),
])
def test_parse_spec(spec, expected):
    assert parse_spec(spec) == expected


def test_parse_spec_rejects_garbage():
    with pytest.raises(WamError):
        parse_spec("what is this?")


# -- inventory -------------------------------------------------------------------
def test_inventory_groups_folders(cfg, fakes, wow):
    a = addons_dir(wow)
    write_addon(a, "DBM-Core", "## Title: DBM Core\n## X-Curse-Project-ID: 8814\n")
    write_addon(a, "DBM-StatusBarTimers", "## Title: DBM Timers\n## X-Curse-Project-ID: 8814\n")
    write_addon(a, "DBM-Raids-X", "## Title: DBM Raids\n## Dependencies: DBM-Core\n")
    write_addon(a, "WeakAuras", "## Title: WeakAuras\n## X-Website: https://github.com/WeakAuras/WeakAuras2\n")
    write_addon(a, "WeakAuras_Options", "## Title: WA Options\n## Dependencies: WeakAuras\n")
    write_addon(a, "Lonely", "## Title: Lonely\n")
    m = manager(cfg, fakes)
    inv = {g.name: g for g in m.inventory()}
    assert sorted(inv) == ["DBM Core", "Lonely", "WeakAuras"]
    assert inv["DBM Core"].folder_names == ["DBM-Core", "DBM-Raids-X", "DBM-StatusBarTimers"]
    assert inv["DBM Core"].curse_id == 8814
    assert inv["WeakAuras"].folder_names == ["WeakAuras", "WeakAuras_Options"]
    assert m.source_for(inv["WeakAuras"]) == "github"
    assert m.source_for(inv["Lonely"]) is None


def test_find(cfg, fakes, wow):
    a = addons_dir(wow)
    write_addon(a, "Details", "## Title: Details! Damage Meter\n")
    write_addon(a, "DetailsFramework", "## Title: Details Framework\n")
    m = manager(cfg, fakes)
    assert m.find(["details"])[0].main.folder == "Details"  # exact folder match wins
    assert m.find(["damage"])[0].main.folder == "Details"
    with pytest.raises(WamError, match="several"):
        m.find(["detail"])
    with pytest.raises(WamError, match="not installed"):
        m.find(["nothing"])


# -- check + update ------------------------------------------------------------------
def test_check_and_update_curseforge(cfg, fakes, wow, downloads, tmp_path):
    cf, _ = fakes
    a = addons_dir(wow)
    write_addon(a, "Current", "## Title: Current\n## Version: 2.0.0\n## X-Curse-Project-ID: 1\n")
    write_addon(a, "Old", "## Title: Old\n## Version: 1.0.0\n## X-Curse-Project-ID: 2\n", files={"stale.lua": "x"})
    write_addon(a, "Classic", "## Title: Classic\n## X-Curse-Project-ID: 3\n")
    write_addon(a, "Untracked", "## Title: Untracked\n")
    cf.add(1, "Current", 100, "Current-2.0.0.zip", folders=["Current"])
    cf.add(2, "Old", 200, "Old-1.1.0.zip", folders=["Old", "Old_Config"], url="https://cdn/old.zip")
    cf.add(3, "Classic", 300, "Classic-1.zip", folders=["Classic"], type_id=67408)
    downloads["https://cdn/old.zip"] = make_zip(tmp_path / "old.zip", {
        "Old/Old.toc": "## Title: Old\n## Version: 1.1.0\n## X-Curse-Project-ID: 2\n", "Old/new.lua": "",
        "Old_Config/Old_Config.toc": "## Title: Old Config\n",
    })

    m = manager(cfg, fakes)
    infos = by_name(m.check(m.inventory()))
    assert infos["Current"].status == OK
    assert infos["Old"].status == MAYBE        # local version not in latest file name
    assert infos["Old"].latest == "Old-1.1.0"
    assert infos["Classic"].status == NOFILE   # no retail file
    assert infos["Untracked"].status == UNTRACKED

    assert m.apply(infos["Old"]) == []
    assert (a / "Old" / "new.lua").exists() and not (a / "Old" / "stale.lua").exists()
    assert (a / "Old_Config").is_dir()
    state = json.loads((wow / "_retail_" / "Interface" / "wam-state.json").read_text())
    assert state["addons"]["curseforge:2"]["file_id"] == 200
    assert state["addons"]["curseforge:2"]["folders"] == ["Old", "Old_Config"]
    assert not (wow / "_retail_" / "Interface" / ".wam-tmp").exists()

    # Now tracked by file id: a newer file is a definite update.
    m = manager(cfg, fakes)
    assert by_name(m.check(m.inventory()))["Old"].status == OK
    cf.add(2, "Old", 201, "Old-1.2.0.zip", folders=["Old"])
    info = by_name(m.check(m.inventory()))["Old"]
    assert info.status == UPDATE
    assert info.addon.folder_names == ["Old", "Old_Config"]


def test_github_update_and_tag_tracking(cfg, fakes, wow, downloads, tmp_path):
    _, gh = fakes
    a = addons_dir(wow)
    write_addon(a, "Foo", "## Title: Foo\n## Version: v1.0\n## X-Github: me/Foo\n")
    gh.add("me/Foo", "v1.1", ["Foo-v1.1.zip", "Foo-v1.1-classic.zip"])
    url = "https://github.com/me/Foo/releases/download/v1.1/Foo-v1.1.zip"
    downloads[url] = make_zip(tmp_path / "foo.zip", {"Foo/Foo.toc": "## Title: Foo\n## Version: v1.1\n"})
    m = manager(cfg, fakes)
    info = m.check(m.inventory())[0]
    assert (info.status, info.latest, info.asset["name"]) == (MAYBE, "v1.1", "Foo-v1.1.zip")
    m.apply(info)
    m = manager(cfg, fakes)
    assert m.check(m.inventory())[0].status == OK
    gh.add("me/Foo", "v1.2", ["Foo-v1.2.zip"])
    assert m.check(m.inventory())[0].status == UPDATE


def test_refuses_archive_with_different_folders(cfg, fakes, wow, downloads, tmp_path):
    _, gh = fakes
    write_addon(addons_dir(wow), "Foo", "## Title: Foo\n## X-Github: me/Foo\n")
    gh.add("me/Foo", "v2", ["Foo.zip"])
    downloads["https://github.com/me/Foo/releases/download/v2/Foo.zip"] = make_zip(tmp_path / "x.zip", {"Bar/Bar.toc": ""})
    m = manager(cfg, fakes)
    with pytest.raises(WamError, match="does not match"):
        m.apply(m.check(m.inventory())[0])
    assert not (addons_dir(wow) / "Bar").exists()


def test_curseforge_denied_falls_back_to_github(cfg, fakes, wow, downloads, tmp_path):
    cf, gh = fakes
    write_addon(addons_dir(wow), "Foo", "## Title: Foo\n## Version: 1\n## X-Curse-Project-ID: 5\n## X-Website: https://github.com/me/Foo\n")
    cf.add(5, "Foo", 500, "Foo-2.zip", folders=["Foo"], url=None)
    gh.add("me/Foo", "2", ["Foo-2.zip"])
    downloads["https://github.com/me/Foo/releases/download/2/Foo-2.zip"] = make_zip(tmp_path / "f.zip", {"Foo/Foo.toc": "## Title: Foo\n"})
    m = manager(cfg, fakes)
    info = m.check(m.inventory())[0]
    assert info.source == "curseforge"
    notes = m.apply(info)
    assert "GitHub" in notes[0]
    assert "github:me/Foo" in m.state.records


def test_install_new_addon_and_conflict_confirmation(cfg, fakes, wow, downloads, tmp_path):
    cf, _ = fakes
    write_addon(addons_dir(wow), "!BugGrabber", "## Title: BugGrabber (manual copy)\n")
    cf.add(9, "BugSack", 900, "BugSack-1.zip", folders=["BugSack", "!BugGrabber"], url="https://cdn/bs.zip")
    downloads["https://cdn/bs.zip"] = make_zip(tmp_path / "bs.zip", {"BugSack/BugSack.toc": "## Title: BugSack\n", "!BugGrabber/!BugGrabber.toc": ""})
    m = manager(cfg, fakes)
    asked = []
    with pytest.raises(WamError, match="cancelled"):
        m.install("cf:9", confirm=lambda folders: asked.append(folders) or False)
    assert asked == [["!BugGrabber"]]
    assert not (addons_dir(wow) / "BugSack").exists()

    name, version, _ = m.install("bugsack", confirm=lambda folders: True)
    assert (name, version) == ("BugSack", "BugSack-1")
    assert (addons_dir(wow) / "BugSack" / "BugSack.toc").exists()
    assert [g.name for g in manager(cfg, fakes).inventory()] == ["BugSack"]


def test_identify_links_untracked_addons(cfg, fakes, wow):
    cf, _ = fakes
    a = addons_dir(wow)
    write_addon(a, "Bagnon", "## Title: Bagnon\n")
    write_addon(a, "Bagnon_Config", "## Title: Bagnon Config\n")
    write_addon(a, "Mystery", "## Title: Mystery\n")
    cf.add(77, "Bagnon", 7700, "Bagnon-10.zip", folders=["Bagnon", "Bagnon_Config"])
    cf.add(78, "Mystery Addon", 7800, "Other.zip", folders=["SomethingElse"])  # name matches, folders do not
    m = manager(cfg, fakes)
    results = {addon.name: (mod, folders) for addon, mod, folders in m.identify(m.inventory())}
    assert results["Bagnon"][0]["id"] == 77
    assert results["Bagnon"][1] == ["Bagnon", "Bagnon_Config"]
    assert results["Mystery"][0] is None
    inv = {g.name: g for g in manager(cfg, fakes).inventory()}
    assert inv["Bagnon"].record_key == "curseforge:77"


def test_link_and_unlink(cfg, fakes, wow):
    write_addon(addons_dir(wow), "Foo", "## Title: Foo\n")
    m = manager(cfg, fakes)
    m.link("foo", "gh:me/Foo")
    m = manager(cfg, fakes)
    addon = m.inventory()[0]
    assert m.source_for(addon) == "github" and addon.github == "me/Foo"
    m.unlink([addon])
    assert manager(cfg, fakes).inventory()[0].key is None


def test_state_forgets_deleted_addons(cfg, fakes, wow):
    a = addons_dir(wow)
    write_addon(a, "Foo", "## Title: Foo\n")
    write_addon(a, "Bar", "## Title: Bar\n")
    m = manager(cfg, fakes)
    m.link("Foo", "gh:me/Foo")
    import shutil
    shutil.rmtree(a / "Foo")
    m = manager(cfg, fakes)
    m.link("Bar", "gh:me/Bar")
    assert sorted(m.state.records) == ["github:me/Bar"]


def test_search_curseforge_ranking_and_description(cfg, fakes, wow):
    cf, _ = fakes
    cf.add(1, "Details! Damage Meter", 1, "d.zip", folders=["Details"], summary="Damage meter and more")
    cf.add(2, "Skada", 2, "s.zip", folders=["Skada"], summary="Modular damage meter")
    cf.add(3, "Bagnon", 3, "b.zip", folders=["Bagnon"], summary="Single window bags")
    m = manager(cfg, fakes)
    hits = m.search_curseforge("damage meter", where="all")
    assert [h.name for h in hits] == ["Details! Damage Meter", "Skada"]
    assert [h.name for h in m.search_curseforge("damage meter", where="name")] == ["Details! Damage Meter"]
    assert [h.name for h in m.search_curseforge("bags", where="description")] == ["Bagnon"]
