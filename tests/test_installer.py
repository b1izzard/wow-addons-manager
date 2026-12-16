import os

import pytest

from wam import installer
from wam.errors import InstallError
from wam.installer import install_zip, read_zip_folders

from .conftest import make_zip, write_addon


def test_read_zip_folders_top_level(tmp_path):
    z = make_zip(tmp_path / "a.zip", {
        "Foo/Foo.toc": "", "Foo/core.lua": "", "Foo_Options/Foo_Options_Mainline.toc": "",
        "README.txt": "", "__MACOSX/Foo/._Foo.toc": "",
    })
    assert read_zip_folders(z) == ([], ["Foo", "Foo_Options"])


def test_read_zip_folders_wrapped_in_extra_directory(tmp_path):
    z = make_zip(tmp_path / "a.zip", {"Foo-1.0/Foo/Foo.toc": "", "Foo-1.0/Foo/a.lua": ""})
    assert read_zip_folders(z) == (["Foo-1.0"], ["Foo"])


@pytest.mark.parametrize("bad", ["../evil/evil.toc", "/abs/x.toc", "C:/x/x.toc", "Foo/../../x.toc"])
def test_read_zip_folders_rejects_path_traversal(tmp_path, bad):
    z = make_zip(tmp_path / "a.zip", {"Foo/Foo.toc": "", bad: ""})
    with pytest.raises(InstallError, match="unsafe"):
        read_zip_folders(z)


def test_read_zip_folders_needs_an_addon(tmp_path):
    z = make_zip(tmp_path / "a.zip", {"src/main.lua": "", "Foo.toc": ""})
    with pytest.raises(InstallError, match="does not contain"):
        read_zip_folders(z)


def test_not_a_zip(tmp_path):
    p = tmp_path / "a.zip"
    p.write_text("<html>nope</html>")
    with pytest.raises(InstallError, match="not a valid zip"):
        read_zip_folders(p)


def test_install_replaces_folders_and_keeps_others(tmp_path):
    addons = tmp_path / "AddOns"
    write_addon(addons, "Foo", files={"old.lua": "old"})
    write_addon(addons, "Other", files={"keep.lua": "x"})
    z = make_zip(tmp_path / "a.zip", {"Foo/Foo.toc": "## Version: 2", "Foo/new.lua": "new", "Foo_Sub/Foo_Sub.toc": ""})
    prefix, folders = read_zip_folders(z)
    work = tmp_path / "work"
    install_zip(z, addons, folders, prefix, work_dir=work)
    assert (addons / "Foo" / "new.lua").read_text() == "new"
    assert not (addons / "Foo" / "old.lua").exists()
    assert (addons / "Foo_Sub" / "Foo_Sub.toc").exists()
    assert (addons / "Other" / "keep.lua").exists()


def test_install_keeps_backup_when_asked(tmp_path):
    addons = tmp_path / "AddOns"
    write_addon(addons, "Foo", files={"old.lua": "old"})
    z = make_zip(tmp_path / "a.zip", {"Foo/Foo.toc": ""})
    backup = tmp_path / "backup"
    install_zip(z, addons, ["Foo"], [], work_dir=tmp_path / "work", backup_dir=backup)
    assert (backup / "Foo" / "old.lua").read_text() == "old"


def test_install_rolls_back_on_failure(tmp_path, monkeypatch):
    addons = tmp_path / "AddOns"
    write_addon(addons, "A", files={"v.lua": "old-a"})
    write_addon(addons, "B", files={"v.lua": "old-b"})
    z = make_zip(tmp_path / "a.zip", {"A/A.toc": "", "A/v.lua": "new-a", "B/B.toc": "", "B/v.lua": "new-b"})
    real_move = installer._move
    calls = {"n": 0}

    def flaky_move(src, dst):
        calls["n"] += 1
        if calls["n"] == 4:  # backup A, install A, backup B, -> install B fails
            raise PermissionError("locked")
        real_move(src, dst)

    monkeypatch.setattr(installer, "_move", flaky_move)
    with pytest.raises(InstallError, match="could not replace"):
        install_zip(z, addons, ["A", "B"], [], work_dir=tmp_path / "work")
    monkeypatch.setattr(installer, "_move", real_move)
    assert (addons / "A" / "v.lua").read_text() == "old-a"
    assert (addons / "B" / "v.lua").read_text() == "old-b"


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_install_refuses_to_replace_links(tmp_path):
    addons = tmp_path / "AddOns"
    addons.mkdir()
    checkout = write_addon(tmp_path / "dev", "Foo")
    try:
        os.symlink(checkout, addons / "Foo", target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    z = make_zip(tmp_path / "a.zip", {"Foo/Foo.toc": ""})
    with pytest.raises(InstallError, match="link"):
        install_zip(z, addons, ["Foo"], [], work_dir=tmp_path / "work")
    assert (checkout / "Foo.toc").exists()


def test_windows_unsafe_names_are_skipped(tmp_path):
    z = make_zip(tmp_path / "a.zip", {"Foo/Foo.toc": "", "Foo/CON.lua": "", "Foo/aux": "", "Foo/ok.lua": "", "Foo/bad:name.lua": ""})
    prefix, folders = read_zip_folders(z)
    install_zip(z, tmp_path / "AddOns", folders, prefix, work_dir=tmp_path / "work")
    assert sorted(p.name for p in (tmp_path / "AddOns" / "Foo").iterdir()) == ["Foo.toc", "ok.lua"]
