"""Rank providers within each category. External reads only happen off the request path."""
import asyncio
import json
import logging
import math
import time

from app.database import db_execute, db_query
from app.services import provider_media as media

DAY = 86400
_first_seen = {}
_market = {}
_market_until = 0


async def refresh_market():
    global _market, _market_until
    # IGDB primitive 1 = global game-page visits. Only public IDs leave the server.
    chart = await media.igdb_query("popularity_primitives",
        "fields game_id,value; where popularity_type = 1; sort value desc; limit 500;")
    values = {row["game_id"]: row["value"] for row in chart
              if type(row.get("game_id")) is int and isinstance(row.get("value"), (float, int))
              and math.isfinite(row["value"]) and row["value"] > 0}
    if not values:
        raise ValueError("Empty chart")
    ids = ",".join(map(str, values))
    games = await media.igdb_query("games", f"fields name; where id = ({ids}); limit 500;")
    scores = {}
    for game in games:
        if game.get("id") in values and game.get("name"):
            name = media.game_key(game["name"])
            # An ambiguous title cannot be matched reliably.
            scores[name] = 0 if name in scores else values[game["id"]]
    if not scores:
        raise ValueError("Empty titles")
    _market = scores
    _market_until = time.monotonic() + DAY
    logging.info("IGDB popularity refreshed: %d games", len(scores))


async def remember_launches():
    global _first_seen
    # Products lack a creation timestamp. Baseline existing providers once, and
    # keep their identities even if a supplier temporarily goes out of stock.
    rows = await db_query("SELECT value FROM site_settings WHERE key='catalog:first_seen'")
    history = json.loads(rows[0][0]) if rows else {}
    now = int(time.time())
    active = {group["id"] for group in await media.inventory() if group["active"]}
    added = active - history.keys()
    if added or not rows:
        history.update(dict.fromkeys(added, now if rows else 0))
        await db_execute("""INSERT INTO site_settings(key,value,updated_by)
            VALUES('catalog:first_seen',:data,'catalog') ON CONFLICT(key) DO UPDATE
            SET value=excluded.value, updated_at=CURRENT_TIMESTAMP""", {"data": json.dumps(history)})
    _first_seen = history


async def scheduler():
    next_market = 0
    while True:
        try:
            await remember_launches()
        except Exception as exc:
            logging.warning("Catalog launch dates unavailable: %s", type(exc).__name__)
        if media.enabled() and time.monotonic() >= next_market:
            try:
                await refresh_market()
                next_market = time.monotonic() + 6 * 3600
            except Exception as exc:
                logging.warning("IGDB popularity deferred: %s", type(exc).__name__)
                next_market = time.monotonic() + 1800
        await asyncio.sleep(300)


def rank(category, groups):
    market = _market if category == "Games" and time.monotonic() < _market_until else {}
    metrics = {}
    for name, group in groups.items():
        week = group.pop("_week")
        previous = group.pop("_previous")
        # Smooth low counts so a single sale from zero cannot lead the trend chart.
        trend = max(0, week - previous) / (previous + 3) if week >= 3 else 0
        alias = media.GAME_TITLES.get(name.casefold(), name)
        interest = market.get(media.game_key(alias)) or market.get(media.game_key(name), 0)
        metrics[name] = group["success_count"], trend, interest
    if not metrics:
        return []
    peak_sales, peak_growth, peak_interest = map(max, zip(*metrics.values()))
    now = time.time()
    scores = {}
    for name, (sales, growth, interest) in metrics.items():
        scores[name] = (.5 * sales / (peak_sales or 1)
                        + .3 * growth / (peak_growth or 1)
                        + .2 * interest / (peak_interest or 1))
        launched = _first_seen.get(media.identity(category, name), 0)
        label = ""
        if sales == peak_sales and sales >= 5:
            label = "Terlaris"
        elif growth == peak_growth and growth > 0:
            label = "Trending"
        elif interest == peak_interest and interest > 0:
            label = "Populer"
        elif 0 <= now - launched < 7 * DAY:
            label = "Baru"
        groups[name]["popularity_badge"] = label
    return [groups[name] for name in sorted(groups, key=lambda n: (-scores[n], -metrics[n][0], n.casefold()))]
