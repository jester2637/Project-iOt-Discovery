import json
from pathlib import Path

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.home_hero import DEFAULT_HOTSPOTS, MAX_HOTSPOTS, clean_hotspots, home_hero_config

STATIC = Path(__file__).resolve().parents[1] / "src" / "iot_discovery" / "static"


def _photo(data_dir: Path, name: str = "hero.jpg") -> Path:
    folder = data_dir / "home"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
    return path


def test_no_photo_keeps_illustration(tmp_path):
    config = home_hero_config(tmp_path)
    assert config == {"photo": False, "photo_url": None, "hotspots": []}


def test_photo_uses_default_hotspots(tmp_path):
    _photo(tmp_path)
    config = home_hero_config(tmp_path)
    assert config["photo"] is True
    assert config["photo_url"].startswith("/home/photo?v=")
    assert [spot["id"] for spot in config["hotspots"]] == [spot["id"] for spot in DEFAULT_HOTSPOTS]
    assert {"porch", "front-door", "garage"} <= {spot["id"] for spot in config["hotspots"]}


def test_layout_file_overrides_and_is_cleaned(tmp_path):
    _photo(tmp_path, "hero.webp")
    layout = {
        "hotspots": [
            {"id": "door", "label": "  Front   door ", "x": 41, "y": 120, "area": "Entry"},
            {"label": "Garage", "x": -5, "y": 60, "device_id": "kasa:abc"},
            {"label": "No position"},
            {"label": "Bad", "x": True, "y": 5},
            "not a hotspot",
        ]
    }
    (tmp_path / "home" / "hero.json").write_text(json.dumps(layout), encoding="utf-8")
    config = home_hero_config(tmp_path)
    assert config["hotspots"] == [
        {"id": "door", "label": "Front door", "x": 41.0, "y": 100.0, "area": "Entry"},
        {"id": "spot-2", "label": "Garage", "x": 0.0, "y": 60.0, "device_id": "kasa:abc"},
    ]
    assert "note" not in config


def test_broken_layout_falls_back_with_note(tmp_path):
    _photo(tmp_path)
    (tmp_path / "home" / "hero.json").write_text("{not json", encoding="utf-8")
    config = home_hero_config(tmp_path)
    assert len(config["hotspots"]) == len(DEFAULT_HOTSPOTS)
    assert config["note"].startswith("hero.json ignored")


def test_hotspot_count_is_capped():
    raw = [{"label": f"Spot {n}", "x": 10, "y": 10} for n in range(MAX_HOTSPOTS + 5)]
    assert len(clean_hotspots(raw)) == MAX_HOTSPOTS


def test_photo_routes(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "DATA_DIR", tmp_path)
    client = TestClient(app_module.app)

    assert client.get("/home/photo").status_code == 404
    assert client.get("/api/home/hero").json()["photo"] is False

    _photo(tmp_path)
    response = client.get("/home/photo")
    assert response.status_code == 200
    assert response.content.startswith(b"\xff\xd8")
    assert "private" in response.headers["cache-control"]
    assert client.get("/api/home/hero").json()["photo"] is True


def test_dashboard_has_photo_hero_with_illustration_fallback():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'id="heroPhotoFrame"' in html
    assert 'id="heroPins"' in html
    assert 'class="hero-art"' in html
    assert "/api/home/hero" in script
    assert "homePhotoFailed" in script


def test_home_photos_stay_out_of_git():
    ignore = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
    assert "data/*" in ignore
