"""Shareable URLs use the same publication filters as the storefront."""

import hashlib
import re
from html import escape

from app.services.store_footer import storefront_html


def path(name):
    slug = re.sub("[^a-z0-9]+", "-", name.lower()).strip("-")[:80] or "game"
    # Names containing different punctuation can have the same readable slug.
    return f"/game/{slug}-{hashlib.sha256(name.encode()).hexdigest()[:10]}"


def published(catalog):
    return {
        game["landing_path"]: game
        for category in catalog["categories"]
        if category["name"] == "Games"
        for game in category["providers"]
        if game["items"]
    }


def render(game, base_url):
    canonical = escape(base_url.rstrip("/") + game["landing_path"])
    name = escape(game["name"])
    price = f"Rp{game['min_price']:,.0f}".replace(",", ".")
    title = f"Top Up {name} mulai {price} | LIXAFA"
    description = (
        f"Pilih dari {game['product_count']} pilihan top up {name} mulai {price}. "
        "Periksa tujuan dan total pembayaran, lalu lacak pesananmu di LIXAFA."
    )
    tags = (
        f'<title>{title}</title>\n  <link rel="canonical" href="{canonical}">\n'
        f'  <meta property="og:url" content="{canonical}">\n'
        f'  <meta name="lx-game" content="{name}">'
    )
    page = re.sub(r"<title>[^<]*</title>", lambda _: tags, storefront_html(), count=1)
    for key, value in (
        ('name="description"', description),
        ('property="og:title"', title),
        ('property="og:description"', description),
    ):
        page = re.sub(
            rf'<meta {key} content="[^"]*">', lambda _: f'<meta {key} content="{value}">', page, count=1
        )
    return (
        page.replace('class="hero-title">Mau top up', 'class="hero-title">Top up')
        .replace(
            'class="hero-title-accent gold-shimmer">apa hari ini?',
            f'class="hero-title-accent gold-shimmer">{name}',
        )
        .replace("Pilih produk, cek total harga, lalu pantau pesananmu di sini.", description)
    )
