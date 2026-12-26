"""An empty answer means the destination needs manual confirmation."""
from typing import Optional

import httpx

from app.core.settings import settings


async def check_game_nickname(game_code: str, user_id: str, zone_id: str = "") -> Optional[str]:
    if not settings.nickname_lookup_url or not user_id.strip():
        return None
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            response = await client.post(
                settings.nickname_lookup_url,
                json={"game_code": game_code, "user_id": user_id, "zone_id": zone_id},
            )
            response.raise_for_status()
            data = response.json()
        if isinstance(data, dict) and data.get("verified") is True:
            nickname = data.get("nickname")
            if isinstance(nickname, str) and 0 < len(nickname.strip()) <= 100:
                return nickname.strip()
    except (httpx.HTTPError, ValueError):
        pass
    return None
