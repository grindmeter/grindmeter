import json

from mctracker.discovery import InstanceResolver, discover, norm


def make_official(tmp_path):
    mc = tmp_path / ".minecraft"
    (mc / "logs").mkdir(parents=True)
    (mc / "2b2t" / "logs").mkdir(parents=True)
    profiles = {"profiles": {
        "a": {"name": "fabric-loader-1.21.10", "lastVersionId": "fabric-loader-0.18.4-1.21.10",
              "lastUsed": "2026-09-18T21:16:48.848Z"},
        "b": {"name": "OptiFine", "lastVersionId": "1.21.10-OptiFine_HD_U_J7_pre11",
              "lastUsed": "2026-09-15T13:56:28.837Z"},
        "c": {"name": "2b2t", "lastVersionId": "fabric-loader-0.18.4-1.21.10",
              "gameDir": str(mc / "2b2t"), "lastUsed": "2026-08-09T15:42:08.252Z"},
        "d": {"name": "", "type": "latest-release", "lastVersionId": "latest-release"},
    }}
    (mc / "launcher_profiles.json").write_text(json.dumps(profiles), encoding="utf-8")
    return mc


def test_official_profile_by_version(tmp_path, cfg):
    mc = make_official(tmp_path)
    r = InstanceResolver(cfg, official_dir=str(mc))
    assert r.identify(str(mc), "fabric-loader-0.18.4-1.21.10").name == "fabric-loader-1.21.10"
    assert r.identify(str(mc), "1.21.10-OptiFine_HD_U_J7_pre11").name == "OptiFine"
    inst = r.identify(str(mc), "1.20.6")
    assert (inst.name, inst.launcher) == ("1.20.6", "official")


def test_official_custom_gamedir(tmp_path, cfg):
    mc = make_official(tmp_path)
    r = InstanceResolver(cfg, official_dir=str(mc))
    inst = r.identify(str(mc / "2b2t"), "fabric-loader-0.18.4-1.21.10")
    assert (inst.name, inst.launcher) == ("2b2t", "official")


def test_path_based_launchers(cfg, tmp_path):
    r = InstanceResolver(cfg, official_dir=str(tmp_path / "none"))
    cases = {
        r"C:\Users\joueur\AppData\Roaming\ModrinthApp\profiles\Vanilla Plus": ("Vanilla Plus", "modrinth"),
        r"C:\Users\joueur\curseforge\minecraft\Instances\Fabulously Optimized": ("Fabulously Optimized", "curseforge"),
        r"C:\Users\joueur\AppData\Roaming\PrismLauncher\instances\ATM10\minecraft": ("ATM10", "prism"),
        r"C:\Users\joueur\.lunarclient\offline\multiver": ("Lunar Client", "lunar"),
        r"D:\Jeux\Truc\.minecraft": ("Truc", "unknown"),
    }
    for path, expected in cases.items():
        inst = r.identify(path)
        assert (inst.name, inst.launcher) == expected, path
        assert inst.game_dir == path


def test_parent_exe_fallback(cfg, tmp_path):
    r = InstanceResolver(cfg, official_dir=str(tmp_path / "none"))
    assert r.identify(r"D:\x\inst", None, "Modrinth App.exe").launcher == "modrinth"


def test_manual_instance_wins(cfg, tmp_path):
    cfg = dict(cfg, instances=[{"path": r"C:\Users\joueur\AppData\Roaming\ModrinthApp\profiles\X",
                                "name": "Mon X", "launcher": "az"}])
    r = InstanceResolver(cfg, official_dir=str(tmp_path / "none"))
    inst = r.identify(r"c:/users/joueur/appdata/roaming/modrinthapp/profiles/x")
    assert (inst.name, inst.launcher) == ("Mon X", "az")


def test_norm():
    assert norm(r"C:\A\B\\") == norm("c:/a/b")


def test_discover(tmp_path, cfg):
    mc = make_official(tmp_path)
    prof = tmp_path / "ModrinthApp" / "profiles"
    (prof / "Vanilla Plus" / "mods").mkdir(parents=True)
    (prof / "vide").mkdir()  # pas de marqueur -> ignoré
    cfg = dict(cfg, discovery={"auto": True, "globs": [str(mc), str(prof) + "/*"]})
    found = {i.name: i for i in discover(cfg, InstanceResolver(cfg, official_dir=str(mc)))}
    assert set(found) == {".minecraft (partagé)", "2b2t", "Vanilla Plus"}
    assert found["Vanilla Plus"].launcher == "modrinth"
