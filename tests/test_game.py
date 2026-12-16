import pytest

from wam.errors import ConfigError
from wam.game import EXPANSION_BY_KEY, resolve_install
from wam.github import pick_from_manifest

BUILD_INFO = (
    "Branch!STRING:0|Active!DEC:1|Build Key!HEX:16|Version!STRING:0|Product!STRING:0\n"
    "eu|1|abc|11.2.7.65000|wow\n"
    "eu|1|def|5.5.3.64000|wow_classic\n"
    "eu|1|ghi|1.15.8.63000|wow_classic_era\n"
    "eu|1|jkl|1.16.0.65000|wow_forever\n"
)


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "World of Warcraft"
    for d in ("_retail_", "_classic_", "_classic_era_", "_forever_", "_event_"):
        (r / d / "Interface" / "AddOns").mkdir(parents=True)
    (r / "_forever_" / ".flavor.info").write_text("Product Flavor!STRING:0\nwow_forever\n")
    (r / ".build.info").write_text(BUILD_INFO)
    return r


def test_resolve_from_root_and_flavor(root):
    g = resolve_install(str(root), "retail", None)
    assert g.addons_dir == root / "_retail_" / "Interface" / "AddOns"
    assert (g.expansion.key, g.expansion_source) == ("retail", "client")
    g = resolve_install(str(root), "classic", None)
    assert (g.flavor, g.expansion.key) == ("classic", "mists")
    g = resolve_install(str(root), "classic_era", None)
    assert g.expansion.key == "vanilla"


@pytest.mark.parametrize("sub", ["_classic_era_", "_classic_era_/Interface", "_classic_era_/Interface/AddOns"])
def test_resolve_from_sub_folders_ignores_flavor_setting(root, sub):
    g = resolve_install(str(root / sub), "retail", None)
    assert g.flavor == "classic_era"
    assert g.addons_dir == root / "_classic_era_" / "Interface" / "AddOns"
    assert g.expansion.key == "vanilla"


def test_unknown_client_folder_and_override(root):
    g = resolve_install(str(root / "_event_"), None, None)
    assert (g.flavor, g.expansion.key, g.expansion_source) == ("event", "retail", "default for flavor")
    g = resolve_install(str(root / "_event_"), None, "vanilla")
    assert (g.expansion.key, g.expansion_source) == ("vanilla", "config")


@pytest.mark.parametrize("args", [("ROOT", "forever"), ("ROOT/_forever_", None), ("ROOT/_forever_/Interface/AddOns", "retail")])
def test_forever_flavor(root, args):
    # the client version starts with 1 (see BUILD_INFO), but Forever is not Classic Era
    path, flavor = args
    g = resolve_install(path.replace("ROOT", str(root)), flavor, None)
    assert g.addons_dir == root / "_forever_" / "Interface" / "AddOns"
    assert (g.flavor, g.expansion.key, g.expansion_source) == ("forever", "forever", "client folder")
    assert g.expansion.toc_suffixes == ("Camelot", "Mainline")
    g = resolve_install(path.replace("ROOT", str(root)), flavor, "retail")
    assert (g.expansion.key, g.expansion_source) == ("retail", "config")


def test_resolve_errors(root, tmp_path):
    with pytest.raises(ConfigError, match="does not exist"):
        resolve_install(str(root), "ptr", None)
    with pytest.raises(ConfigError, match="unknown flavor"):
        resolve_install(str(root), "nope", None)
    with pytest.raises(ConfigError, match="unknown game version"):
        resolve_install(str(root), "retail", "nope")


def test_manifest_flavor_name_beats_interface_number():
    assets = [{"name": "A-forever.zip"}, {"name": "A.zip"}]
    manifest = {"releases": [
        {"filename": "A-forever.zip", "metadata": [{"flavor": "forever", "interface": 16001}]},
        {"filename": "A.zip", "metadata": [{"flavor": "mainline", "interface": 120000}]},
    ]}
    assert pick_from_manifest(manifest, assets, EXPANSION_BY_KEY["vanilla"]) is None
    assert pick_from_manifest(manifest, assets, EXPANSION_BY_KEY["retail"])["name"] == "A.zip"
    assert pick_from_manifest(manifest, assets, EXPANSION_BY_KEY["forever"])["name"] == "A-forever.zip"
    # entries without a flavor name fall back to the interface number
    old = {"releases": [{"filename": "A.zip", "metadata": [{"interface": 11507}]}]}
    assert pick_from_manifest(old, assets, EXPANSION_BY_KEY["vanilla"])["name"] == "A.zip"
    old = {"releases": [{"filename": "A-forever.zip", "metadata": [{"interface": 16001}]}]}
    assert pick_from_manifest(old, assets, EXPANSION_BY_KEY["forever"])["name"] == "A-forever.zip"
    assert pick_from_manifest(old, assets, EXPANSION_BY_KEY["vanilla"]) is None
