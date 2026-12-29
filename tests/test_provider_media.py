import httpx
import pytest
from fastapi import HTTPException

from app.services import provider_media as covers


@pytest.mark.asyncio
async def test_igdb_sources_are_restricted_and_tokens_are_reused(monkeypatch):
    monkeypatch.setenv("IGDB_CLIENT_ID", "test-app")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "test-secret")
    monkeypatch.delenv("IGDB_MEDIA_ENABLED", raising=False)
    assert not covers.enabled()
    monkeypatch.setenv("IGDB_MEDIA_ENABLED", "true")
    monkeypatch.setattr(covers, "_token", ("", "", 0))
    requests = []

    def respond(request):
        requests.append(request.url.host)
        if request.url.host == "id.twitch.tv":
            assert b"test-secret" in request.content
            return httpx.Response(200, json={"access_token":"test-token","expires_in":3600})
        if request.url.host == "api.igdb.com":
            assert request.headers["Authorization"] == "Bearer test-token"
            return httpx.Response(200, json=[
                {"name":"Game","cover":{"image_id":"co123"}},
                {"name":"Bad","cover":{"image_id":"../bad"}},
            ])
        assert request.url.host == "images.igdb.com" and "Authorization" not in request.headers
        return httpx.Response(200, content=b"test-image")

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    for _ in range(2):
        assert await covers.search("Game") == [dict(name="Game",code="co123")]
    assert requests.count("id.twitch.tv") == 1
    assert await covers.download("co123") == b"test-image"
    with pytest.raises(HTTPException):
        await covers.download("https://example.com/file")


@pytest.mark.asyncio
async def test_free_game_exact_match_no_account(monkeypatch):
    monkeypatch.delenv("IGDB_MEDIA_ENABLED", raising=False)
    monkeypatch.setattr(covers, "_game_index", {})
    monkeypatch.setattr(covers, "_index_until", 0)
    urls = []

    def respond(request):
        urls.append(str(request.url))
        assert "authorization" not in request.headers
        if request.url.path == "/api/games":
            return httpx.Response(200, json=[
                {"title":"Valorant", "id":4, "thumbnail":"https://invalid.test/ignore.jpg"},
                {"title":"PUBG: Battlegrounds", "id":5},
                {"title":"Same", "id":6}, {"title":"Same", "id":7},
            ])
        return httpx.Response(200, content=b"image")

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    assert await covers.automatic_cover({"name":"VALORANT"}) == (b"image", "FreeToGame")
    for title in ("Same", "PUBG Mobile", "Valorant Mobile"):
        assert await covers.automatic_cover({"name":title}) == (None, "")
    assert urls == ["https://www.freetogame.com/api/games", "https://www.freetogame.com/g/4/thumbnail.jpg"]


@pytest.mark.asyncio
async def test_auto_does_not_replace_existing_or_locked(monkeypatch):
    async def read(*args):
        return []
    monkeypatch.setattr(covers, "db_query", read)
    group = dict(category="Games", id="x", original="/web/existing.jpg")
    assert await covers.save(group, "admin", "auto") == "skipped"

    async def locked(*args):
        return [('{"locked":true}',)]
    monkeypatch.setattr(covers, "db_query", locked)
    with pytest.raises(HTTPException) as err:
        await covers.save(group, "admin", "auto")
    assert err.value.status_code == 409


def test_artwork_is_local_and_escapes_labels():
    from xml.etree import ElementTree
    from app.services import cover_art
    assert cover_art.fallback("Games", "Free Fire") == "/web/art/free-fire.svg"
    assert cover_art.fallback("Games", "A & B").endswith("name=A+%26+B")
    for name in ("A & B", '<script>"x"</script>', "Magic Chess: Go Go", "A"*120):
        svg = cover_art.render("Games", name)
        assert "<SCRIPT" not in svg
        ElementTree.fromstring(svg)


@pytest.mark.asyncio
async def test_auto_persists_local_webp_and_credit(monkeypatch, tmp_path):
    import io
    import json
    from PIL import Image
    monkeypatch.setattr(covers.media, "UPLOAD_ROOT", tmp_path)
    image = io.BytesIO()
    Image.new("RGB", (1200, 600), "green").save(image, "JPEG")
    saved = {}

    async def lookup(group):
        return image.getvalue(), "FreeToGame"

    async def read(*args):
        return []

    async def write(sql, fields):
        saved.update(json.loads(fields["value"]))
        return 1

    monkeypatch.setattr(covers, "automatic_cover", lookup)
    monkeypatch.setattr(covers, "db_query", read)
    monkeypatch.setattr(covers, "db_execute_rowcount", write)
    group = dict(id="x", category="Games", original="", name="Valorant")
    assert await covers.save(group, "scheduler", "auto") == "saved"
    assert saved["source"] == "FreeToGame" and not saved["locked"]
    assert covers.available(saved["url"])
    with Image.open(next((tmp_path / "products").glob("*.webp"))) as result:
        assert result.size == (960, 480)


def test_cover_response_is_svg_and_cacheable():
    from fastapi.testclient import TestClient
    from app.main import app
    response = TestClient(app).get("/api/provider-cover.svg", params={"category":"Games", "name":"Magic Chess"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert "public" in response.headers["cache-control"]
    assert "MAGIC CHESS" in response.text


def test_old_cover_preview_recovers_insert_and_keeps_original(monkeypatch, tmp_path):
    from PIL import Image
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setattr(covers.media, "UPLOAD_ROOT", tmp_path)
    name = "a"*32 + ".webp"
    source = tmp_path / "products" / name
    source.parent.mkdir()
    image = Image.new("RGB", (960, 480), "#112233")
    image.paste(Image.new("RGB", (225, 225), "orange"), (367, 127))
    image.save(source, "WEBP", quality=86)
    old = source.read_bytes()
    url = "/web/uploads/admin/products/" + name
    record = {"url": url, "locked": True}
    path = covers.display_url(record)
    response = TestClient(app).get(path)
    assert response.status_code == 200 and "immutable" in response.headers["cache-control"]
    assert response.content == covers.legacy_preview(name).read_bytes()
    assert source.read_bytes() == old
    assert covers.display_url(dict(record, layout="fill")) == url
    with Image.open(covers.legacy_preview(name)) as fixed:
        assert fixed.size == (960, 480)
        assert fixed.getchannel("R").getextrema()[0] > 235
    with pytest.raises(HTTPException):
        covers.legacy_preview("../"+name)


def test_small_upload_fills_card(monkeypatch, tmp_path):
    import io
    from PIL import Image
    monkeypatch.setattr(covers.media, "UPLOAD_ROOT", tmp_path)
    buf = io.BytesIO()
    Image.new("RGB", (365, 206), "white").save(buf, "JPEG")
    filename = covers.convert(buf.getvalue()).split("/")[-1]
    with Image.open(tmp_path / "products" / filename) as card:
        assert card.size == (960, 480)
        assert card.getchannel("G").getextrema()[0] > 245


def test_mobile_titles_do_not_match_pc_editions(monkeypatch):
    monkeypatch.setattr(covers, "_game_index", {"pubg battlegrounds": 1, "mobile legends bang bang": 2})
    assert covers._indexed_game("PUBG Mobile") is None
    assert covers._indexed_game("Mobile Legends") == 2


@pytest.mark.asyncio
async def test_preview_all_is_read_only_and_not_first_result(monkeypatch):
    from unittest.mock import AsyncMock
    monkeypatch.setenv("IGDB_MEDIA_ENABLED", "preview")
    monkeypatch.setenv("IGDB_CLIENT_ID", "test")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "test")
    assert covers.preview_enabled() and not covers.enabled()
    group = dict(id="v", category="Games", active=1, name="Valorant", locked=True, original="")
    lookup = AsyncMock(return_value=[dict(name="Valor of Man", code="other"), dict(name="Valorant", code="correct")])
    write = AsyncMock()
    monkeypatch.setattr(covers, "search", lookup)
    monkeypatch.setattr(covers, "db_query", AsyncMock(return_value=[]))
    monkeypatch.setattr(covers, "db_execute_rowcount", write)
    assert await covers.preview_game(group) == dict(result="preview", code="correct")
    lookup.assert_awaited_once_with("Valorant", preview=True)
    with pytest.raises(HTTPException):
        await covers.save(group, "admin", "generate")
    lookup.return_value = [dict(name="Valorant Mobile", code="wrong")]
    assert await covers.preview_game(group) == dict(result="review")
    assert await covers.preview_game(dict(group, active=0)) == dict(result="skipped")
    write.assert_not_awaited()


@pytest.mark.asyncio
async def test_generate_protects_manual_and_locked_covers(monkeypatch):
    from unittest.mock import AsyncMock
    group = dict(id="x", category="Games", active=1, name="Free Fire", original="")
    monkeypatch.setattr(covers, "enabled", lambda: True)
    lookup = AsyncMock(return_value=[dict(name="Free Fire Max", code="wrong")])
    monkeypatch.setattr(covers, "search", lookup)
    for old in ['{"source":"Manual"}', '{"locked":true}']:
        monkeypatch.setattr(covers, "db_query", AsyncMock(return_value=[(old,)]))
        assert await covers.save(group, "admin", "generate") == "skipped"
    lookup.assert_not_awaited()
    monkeypatch.setattr(covers, "db_query", AsyncMock(return_value=[]))
    assert await covers.save(group, "admin", "generate") == "review"
    lookup.return_value = [dict(name="Free Fire", code="yes")]
    monkeypatch.setattr(covers, "download", AsyncMock(return_value=b"content"))
    monkeypatch.setattr(covers, "convert", lambda image, **kwargs: "local.webp")
    write = AsyncMock(return_value=1)
    monkeypatch.setattr(covers, "db_execute_rowcount", write)
    assert await covers.save(group, "admin", "generate") == "saved"
    assert '"source": "IGDB"' in write.await_args.args[1]["value"]


def test_igdb_cover_first_then_art_ranked_by_poster_ratio():
    game = dict(name="Example", cover={"image_id": "poster"}, artworks=[
        dict(image_id="portrait", width=1100, height=1400),
        dict(image_id="wide", width=1920, height=1080),
        dict(image_id="perfect", width=1280, height=640),
        dict(image_id="tiny", width=320, height=160),
        dict(image_id="../bad", width=1600, height=800),
        dict(image_id="bad", width=1600, height=0),
    ])
    assert covers.game_images(game) == dict(
        name="Example", code="poster", alternatives=["portrait", "wide", "perfect"])
    game["artworks"] = []
    assert covers.game_images(game) == dict(name="Example", code="poster")


def test_portrait_preserves_both_ends_and_uses_entire_height(tmp_path, monkeypatch):
    import io
    from PIL import Image
    monkeypatch.setattr(covers.media, "UPLOAD_ROOT", tmp_path)
    portrait = Image.new("RGB", (300, 400), "green")
    portrait.paste("red", (0, 0, 300, 40))
    portrait.paste("blue", (0, 360, 300, 400))
    buf = io.BytesIO()
    portrait.save(buf, "PNG")
    name = covers.convert(buf.getvalue(), poster=True).split("/")[-1]
    with Image.open(tmp_path / "products" / name) as out:
        assert out.size == (300, 400)
        assert out.getpixel((150, 5))[0] > 220
        assert out.getpixel((150, 395))[2] > 220


@pytest.mark.asyncio
async def test_regenerate_only_unlocked_legacy_igdb(monkeypatch):
    import json
    from unittest.mock import AsyncMock
    state = dict(source="IGDB", url="old.webp", locked=True)
    group = dict(id="test", category="Games", active=True, original="", name="Example")
    async def read(*args):
        return [(json.dumps(state),)]
    async def write(sql, fields):
        state.update(json.loads(fields["value"]))
        return 1
    monkeypatch.setattr(covers, "db_query", read)
    monkeypatch.setattr(covers, "db_execute_rowcount", write)
    monkeypatch.setattr(covers, "available", lambda url: True)
    monkeypatch.setattr(covers, "enabled", lambda: True)
    monkeypatch.setattr(covers, "exact_igdb", AsyncMock(return_value="wide"))
    monkeypatch.setattr(covers, "download", AsyncMock(return_value=b"art"))
    monkeypatch.setattr(covers, "convert", lambda data, **kwargs: "fresh.webp")
    assert await covers.save(group, "admin", "generate") == "skipped"
    state["locked"] = False
    assert await covers.save(group, "admin", "generate") == "saved"
    assert state["url"] == "fresh.webp"
    assert await covers.save(group, "admin", "generate") == "skipped"
