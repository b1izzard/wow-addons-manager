from wam.curseforge import _version_type_matches, latest_file_index
from wam.game import EXPANSION_BY_KEY, expansion_for_interface
from wam.github import pick_by_name, pick_from_manifest

E = EXPANSION_BY_KEY


def assets(*names):
    return [{"name": n, "browser_download_url": f"https://x/{n}"} for n in names]


def test_expansion_for_interface():
    assert expansion_for_interface(11507).key == "vanilla"
    assert expansion_for_interface(20504).key == "tbc"
    assert expansion_for_interface(50500).key == "mists"
    assert expansion_for_interface(110200).key == "retail"
    assert expansion_for_interface(120000).key == "retail"
    assert expansion_for_interface(16001).key == "forever"


def test_manifest_by_flavor_and_interface_prefers_lib_build():
    files = assets("A-v1.zip", "A-v1-nolib.zip", "A-v1-classic.zip", "A-v1-mists.zip")
    manifest = {"releases": [
        {"filename": "A-v1-nolib.zip", "nolib": True, "metadata": [{"flavor": "mainline", "interface": 110200}]},
        {"filename": "A-v1.zip", "nolib": False, "metadata": [{"flavor": "mainline", "interface": 110200}]},
        {"filename": "A-v1-classic.zip", "nolib": False, "metadata": [{"flavor": "classic", "interface": 11507}]},
        {"filename": "A-v1-mists.zip", "nolib": False, "metadata": [{"interface": [50500]}]},
    ]}
    assert pick_from_manifest(manifest, files, E["retail"])["name"] == "A-v1.zip"
    assert pick_from_manifest(manifest, files, E["vanilla"])["name"] == "A-v1-classic.zip"
    assert pick_from_manifest(manifest, files, E["mists"])["name"] == "A-v1-mists.zip"
    assert pick_from_manifest(manifest, files, E["cata"]) is None
    assert pick_from_manifest("garbage", files, E["retail"]) is None


def test_pick_by_name():
    files = assets("A-1.0.zip", "A-1.0-classic.zip", "A-1.0-bcc.zip", "A-1.0-nolib.zip", "source.tar.gz")
    assert pick_by_name(files, E["retail"])["name"] == "A-1.0.zip"
    assert pick_by_name(files, E["vanilla"])["name"] == "A-1.0-classic.zip"
    assert pick_by_name(files, E["tbc"])["name"] == "A-1.0-bcc.zip"
    # only builds for other clients -> nothing for retail
    assert pick_by_name(assets("A-1.0-classic.zip", "A-1.0-wrath.zip"), E["retail"]) is None
    # one generic zip with TOCs for all clients works everywhere
    assert pick_by_name(assets("A-1.0.zip"), E["cata"])["name"] == "A-1.0.zip"
    assert pick_by_name(assets("notes.txt"), E["retail"]) is None
    # Forever: its own zip first, then a generic one; never a Classic or Retail build
    files = assets("A-1.0.zip", "A-1.0-classic.zip", "A-1.0-forever.zip")
    assert pick_by_name(files, E["forever"])["name"] == "A-1.0-forever.zip"
    assert pick_by_name(files, E["vanilla"])["name"] == "A-1.0-classic.zip"
    assert pick_by_name(files, E["retail"])["name"] == "A-1.0.zip"
    assert pick_by_name(assets("A-1.0-classic.zip", "A-1.0.zip"), E["forever"])["name"] == "A-1.0.zip"
    assert pick_by_name(assets("A-1.0-classic.zip", "A-1.0-mainline.zip"), E["forever"]) is None


def test_latest_file_index_respects_type_and_channel():
    mod = {"latestFilesIndexes": [
        {"fileId": 10, "releaseType": 1, "gameVersionTypeId": 517, "filename": "a"},
        {"fileId": 12, "releaseType": 2, "gameVersionTypeId": 517, "filename": "b"},
        {"fileId": 11, "releaseType": 1, "gameVersionTypeId": 517, "filename": "c"},
        {"fileId": 20, "releaseType": 1, "gameVersionTypeId": 67408, "filename": "d"},
    ]}
    assert latest_file_index(mod, 517, "stable")["fileId"] == 11
    assert latest_file_index(mod, 517, "beta")["fileId"] == 12
    assert latest_file_index(mod, 67408, "stable")["fileId"] == 20
    assert latest_file_index(mod, 79434, "stable") is None


def test_version_type_names():
    assert _version_type_matches("WoW Classic", "vanilla")
    assert not _version_type_matches("WoW Burning Crusade Classic", "vanilla")
    assert _version_type_matches("WoW Burning Crusade Classic", "tbc")
    assert _version_type_matches("WoW Mists of Pandaria Classic", "mists")
    assert _version_type_matches("WoW Cataclysm Classic", "cata")
    assert _version_type_matches("WoW Forever", "forever")
    assert not _version_type_matches("WoW Classic Forever", "vanilla")
    assert not _version_type_matches("WoW Titan Reforged Classic", "vanilla")
