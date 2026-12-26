import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from app.services import media


def test_preview_and_headers(tmp_path, monkeypatch):
    from app.main import app
    monkeypatch.setattr(media, "UPLOAD_ROOT", tmp_path)
    folder = tmp_path / "promos"
    folder.mkdir()
    src = folder / ("a" * 32 + ".png")
    Image.effect_noise((1600, 900), 55).save(src)
    original = src.read_bytes()
    client = TestClient(app)
    url = media.promo_card_url("/web/uploads/admin/promos/" + src.name)
    assert url == "/web/promo-card/" + src.name
    external = "https://example.com/" + src.name
    assert media.promo_card_url(external) == external
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/webp"
    assert "immutable" in response.headers["cache-control"]
    assert len(response.content) < len(original)
    preview = media.promo_preview(src.name)
    with Image.open(preview) as image:
        assert image.size == (800, 450)
    assert src.read_bytes() == original
    modified = preview.stat().st_mtime_ns
    assert client.get(url).content == response.content
    assert preview.stat().st_mtime_ns == modified
    assert client.get("/").headers["cache-control"] == "no-store"
    assert client.get("/web/lixafa.webp").headers["cache-control"].startswith("public")
    assert client.get("/web/promo-card/not-found.png").status_code == 404
    with pytest.raises(HTTPException):
        media.promo_preview("../" + src.name)
