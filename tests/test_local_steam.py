from src.api.local_steam import (
    get_installed_games,
    is_valid_steam_uri,
    parse_app_manifest,
    parse_library_folders,
)


def test_parse_library_folders():
    vdf = '''
    "libraryfolders"
    {
        "0"
        {
            "path"      "C:\\\\Program Files (x86)\\\\Steam"
        }
        "1"
        {
            "path"      "D:\\\\SteamLibrary"
        }
    }
    '''
    paths = parse_library_folders(vdf)
    assert len(paths) == 2
    assert str(paths[1]).endswith("SteamLibrary")


def test_parse_app_manifest_and_get_installed_games(tmp_path):
    steamapps = tmp_path / "steamapps"
    steamapps.mkdir(parents=True)
    acf_content = '''
    "AppState"
    {
        "appid"         "1145360"
        "name"          "Hades"
        "installdir"    "Hades"
        "SizeOnDisk"    "12000000000"
        "StateFlags"    "4"
    }
    '''
    (steamapps / "appmanifest_1145360.acf").write_text(acf_content, encoding="utf-8")
    # Steamworks Common Redistributables debe ignorarse
    (steamapps / "appmanifest_228980.acf").write_text(
        '"AppState" { "appid" "228980" "name" "Steamworks Common Redistributables" }',
        encoding="utf-8",
    )

    parsed = parse_app_manifest(acf_content)
    assert parsed is not None
    assert parsed["appid"] == 1145360
    assert parsed["name"] == "Hades"

    installed = get_installed_games(steam_root=tmp_path)
    assert len(installed) == 1
    assert installed[0]["name"] == "Hades"


def test_steam_uri_security_whitelist():
    assert is_valid_steam_uri("steam://rungameid/1145360") is True
    assert is_valid_steam_uri("steam://store/1245620") is True
    assert is_valid_steam_uri("steam://open/downloads") is True
    assert is_valid_steam_uri("steam://url/SteamIDMyProfile") is True

    # Inyecciones o esquemas no permitidos deben rechazarse
    assert is_valid_steam_uri("steam://rungameid/1145360; calc.exe") is False
    assert is_valid_steam_uri("file:///C:/Windows/System32/cmd.exe") is False
    assert is_valid_steam_uri("https://evil.example.com") is False
