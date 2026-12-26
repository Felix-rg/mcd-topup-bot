import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.services import api_builder as builder
from app.services.provider_profiles import modify, public_profiles


def profile():
    return dict(adapter="custom",kind="supplier",name="Demo",action="create_profile",
                url="https://supplier.invalid",fields={"secret":"sensitive-key"},
                plans={"balance":dict(method="GET", path="/balance",auth="bearer",key="secret",
                                      params={},mapping={"balance":"data.0.amount"})})


def test_builder_roundtrip():
    state = {}
    _, saved = modify(state,profile())
    assert "sensitive-key" not in str(public_profiles(state))
    assert public_profiles(state)[0]["plans"] == saved["plans"]
    assert builder.extract({"data":[{"amount":0}]}, saved["plans"]["balance"]["mapping"]) == {"balance":0}
    with pytest.raises(HTTPException):
        builder.extract({"data":[]},saved["plans"]["balance"]["mapping"])


@pytest.mark.parametrize("change", [dict(method="DELETE"),dict(key="unknown"),dict(path="//bad"),
    dict(headers={"Host":"secret"}),dict(headers={"X-Merchant-ID":"unknown"}),dict(headers={"X-Client-ID":"secret","x-client-id":"secret"}),
    dict(path="/../bad"),dict(params={"sku":"script"}),dict(mapping={"balance":"data()"}),dict(raw="anything")])
def test_reject(change):
    data=profile()
    data["plans"]["balance"].update(change)
    with pytest.raises(HTTPException):
        modify({},data)


def test_approved_read_only(monkeypatch):
    data=profile()
    data["fields"]["merchant"]="mer-abc"
    data["plans"]["balance"]["headers"]={"X-Merchant-ID":"merchant"}
    modify({},data)
    client=AsyncMock()
    called=[]
    async def chunks():
        yield b'{"data":[{"amount":123}]}'
    def stream(method,url,headers):
        assert headers["X-Merchant-ID"]=="mer-abc"
        called.append((method,url,headers["Authorization"]))
        ctx=AsyncMock()
        ctx.__aenter__.return_value=SimpleNamespace(status_code=200,headers={},aiter_raw=chunks)
        return ctx
    def factory(**kw):
        assert not kw["follow_redirects"] and not kw["trust_env"]
        client.__aenter__.return_value=SimpleNamespace(stream=stream)
        return client
    monkeypatch.setattr(builder.httpx,"AsyncClient",factory)
    monkeypatch.delenv("LIXAFA_READ_URLS",raising=False)
    with pytest.raises(HTTPException):
        asyncio.run(builder.read(data,"balance"))
    assert not called
    url="https://supplier.invalid/balance"
    monkeypatch.setenv("LIXAFA_READ_URLS",url)
    assert asyncio.run(builder.read(data,"balance"))=={"balance":123}
    data["plans"]["balance"]["method"]="POST"
    with pytest.raises(HTTPException):
        asyncio.run(builder.read(data,"balance"))
    assert called==[("GET",url,"Bearer sensitive-key")]
