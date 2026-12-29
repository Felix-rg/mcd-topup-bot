import time
from unittest.mock import AsyncMock

import pytest

from app.services import catalog_popularity as pop


def group(name, sales=0, week=0, previous=0):
    return dict(name=name, success_count=sales, _week=week, _previous=previous)


def test_rank_signals_and_badge_thresholds(monkeypatch):
    monkeypatch.setattr(pop, "_market", {"mobile legends bang bang": 0.07})
    monkeypatch.setattr(pop, "_market_until", time.monotonic() + 60)
    monkeypatch.setattr(pop, "_first_seen", {pop.media.identity("Games", "New"): time.time()})
    groups = [group("Mobile Legends"), group("New"), group("Tiny", 1, 1),
              group("Fast", 4, 4), group("Big", 12, 2, 5)]
    ranked = pop.rank("Games", {g["name"]: g for g in groups})
    assert [g["name"] for g in ranked] == ["Big", "Fast", "Mobile Legends", "Tiny", "New"]
    assert [g["popularity_badge"] for g in ranked] == ["Terlaris", "Trending", "Populer", "", "Baru"]
    assert all("_week" not in g for g in ranked)
    for category in ("Data", "Games"):
        if category == "Games":
            monkeypatch.setattr(pop, "_market_until", 0)
        assert not pop.rank(category, {"Mobile Legends": group("Mobile Legends")})[0]["popularity_badge"]


@pytest.mark.asyncio
async def test_chart_matches_ids_not_api_order_and_keeps_last_good_data(monkeypatch):
    monkeypatch.setattr(pop, "_market", {})
    monkeypatch.setattr(pop, "_market_until", 0)
    query = AsyncMock(side_effect=[
        [{"game_id": 1, "value": .7}, {"game_id": 2, "value": .2}],
        [{"id": 2, "name": "Other"}, {"id": 1, "name": "Free Fire"}],
        [],
    ])
    monkeypatch.setattr(pop.media, "igdb_query", query)
    await pop.refresh_market()
    with pytest.raises(ValueError):
        await pop.refresh_market()
    assert pop._market == {"free fire": .7, "other": .2}
    assert "popularity_type = 1" in query.await_args_list[0].args[1]


@pytest.mark.asyncio
async def test_baseline_and_reactivation(monkeypatch):
    monkeypatch.setattr(pop, "_first_seen", {})
    existing = dict(id="a", active=True)
    added = dict(id="b", active=True)
    monkeypatch.setattr(pop.media, "inventory", AsyncMock(side_effect=[[existing], [existing, added], [added]]))
    monkeypatch.setattr(pop, "db_query", AsyncMock(side_effect=[[], [('{"a":0}',)], [('{"a":0,"b":111}',)]]))
    write = AsyncMock()
    monkeypatch.setattr(pop, "db_execute", write)
    await pop.remember_launches()
    assert pop._first_seen == {"a": 0}
    await pop.remember_launches()
    assert pop._first_seen["b"] > 0
    await pop.remember_launches()
    assert pop._first_seen["b"] == 111
    assert write.await_count == 2
