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
