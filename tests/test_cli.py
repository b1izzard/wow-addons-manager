import json

import pytest

from wam import cli
from wam.manager import Manager

from .conftest import FakeCurseForge, FakeGitHub, make_zip, write_addon


@pytest.fixture
def fakes(monkeypatch):
    cf, gh = FakeCurseForge(), FakeGitHub()
    monkeypatch.setattr(cli, "_manager", lambda cfg: Manager(cfg, cf=cf, gh=gh))
    return cf, gh


def run(capsys, *argv):
    code = cli.main(["--no-color", *argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_help_and_version(capsys):
    assert cli.main([]) == 0
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert "wam" in capsys.readouterr().out


def test_config_roundtrip(wow, capsys, tmp_path):
    code, out, _ = run(capsys, "config", "--wow-path", str(wow), "--curseforge-key", "secret-key-123", "--channel", "beta")
    assert code == 0
    saved = json.loads((tmp_path / "config" / "config.json").read_text())
    assert saved["channel"] == "beta" and saved["curseforge_api_key"] == "secret-key-123"
    assert "secret-key-123" not in out and "secr..." in out
    assert "Retail" in out
    code, out, _ = run(capsys, "config", "--unset", "channel")
    assert json.loads((tmp_path / "config" / "config.json").read_text()).get("channel") is None


def test_missing_wow_path_is_a_config_error(wow, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr("wam.game.autodetect_root", lambda: None)
    code, _, err = run(capsys, "list")
    assert code == 2 and "not found" in err
    code, _, err = run(capsys, "--wow-path", str(tmp_path / "nope"), "list")
    assert code == 2 and "does not exist" in err


def test_list_check_update_flow(wow, capsys, fakes, downloads, tmp_path):
    cf, _ = fakes
    addons = wow / "_retail_" / "Interface" / "AddOns"
    write_addon(addons, "Foo", "## Title: Foo\n## Version: 1.0\n## X-Curse-Project-ID: 1\n")
    write_addon(addons, "Bar", "## Title: Bar\n## Version: 3.0\n## X-Curse-Project-ID: 2\n")
    write_addon(addons, "Lost", "## Title: Lost\n")
    cf.add(1, "Foo", 10, "Foo-1.1.zip", folders=["Foo"], url="https://cdn/foo.zip")
    cf.add(2, "Bar", 20, "Bar-3.0.zip", folders=["Bar"])
    downloads["https://cdn/foo.zip"] = make_zip(tmp_path / "foo.zip", {"Foo/Foo.toc": "## Title: Foo\n## Version: 1.1\n"})

    code, out, _ = run(capsys, "--wow-path", str(wow), "list")
    assert code == 0 and "cf:1" in out and "Lost" in out

    code, out, _ = run(capsys, "--wow-path", str(wow), "check")
    assert code == 0
    assert "Foo" in out and "update available?" in out and "Bar" not in out.split("Status")[1].split("\n\n")[0]
    assert "1 update(s) available" in out and "Lost" in out

    code, out, _ = run(capsys, "--wow-path", str(wow), "update", "--dry-run")
    assert code == 0 and "Dry run" in out

    code, out, _ = run(capsys, "--wow-path", str(wow), "update", "foo")
    assert code == 0 and "done" in out
    assert "Version: 1.1" in (addons / "Foo" / "Foo.toc").read_text()

    code, out, _ = run(capsys, "--wow-path", str(wow), "update", "--yes")
    assert "Everything is up to date" in out


def test_update_failure_sets_exit_code(wow, capsys, fakes, downloads, tmp_path):
    cf, _ = fakes
    addons = wow / "_retail_" / "Interface" / "AddOns"
    write_addon(addons, "Foo", "## Title: Foo\n## X-Curse-Project-ID: 1\n")
    cf.add(1, "Foo", 10, "Foo-2.zip", folders=["Foo"], url=None)
    code, out, _ = run(capsys, "--wow-path", str(wow), "update", "-y")
    assert code == 1 and "does not allow" in out


def test_search_without_key_uses_github_only(wow, capsys, monkeypatch):
    monkeypatch.setattr("wam.github.GitHub.search_repositories", lambda self, q, where="all": [
        {"name": "Details-Damage-Meter", "full_name": "Tercioo/Details-Damage-Meter",
         "description": "World of Warcraft damage meter", "stargazers_count": 1234, "owner": {"login": "Tercioo"}},
        {"name": "unrelated", "full_name": "x/unrelated", "description": "nothing"},
    ])
    code, out, err = run(capsys, "--wow-path", str(wow), "search", "damage", "meter")
    assert code == 0
    assert "CurseForge is skipped" in err
    assert "gh:Tercioo/Details-Damage-Meter" in out and "x/unrelated" not in out


def test_check_without_curseforge_key_prints_one_hint(wow, capsys):
    addons = wow / "_retail_" / "Interface" / "AddOns"
    write_addon(addons, "Foo", "## Title: Foo\n## X-Curse-Project-ID: 1\n")
    write_addon(addons, "Bar", "## Title: Bar\n## X-Curse-Project-ID: 2\n")
    code, out, err = run(capsys, "--wow-path", str(wow), "check")
    assert code == 0
    assert "2 CurseForge addon(s) skipped because no API key" in err
    assert "No addons with a known source to check" in out
