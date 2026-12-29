"""Local storefront artwork, independent of any image provider."""
from hashlib import sha256
from html import escape
from textwrap import wrap
from urllib.parse import urlencode

PALETTE = ("#ff853c", "#9163ff", "#2584ff", "#18c5ab", "#f04776", "#eeb32e", "#38b9ec")
SYMBOLS = {
    "game": '<path d="M-47-40Q-69-41-76-5L-85 39Q-85 75-54 56L-30 34H30L54 56Q85 75 85 39L76-5Q69-41 47-40Z"/><path d="M-58-3H-24M-41-20V14M32 7h1M52-12h1"/>',
    "chess": '<path d="M-52 48L-41 12Q-6 0-7-20L-46-3L-61-19L-30-58L-34-80L-3-66Q57-49 45 48ZM-57 68H54M-25-38h2"/>',
    "ticket": '<path d="M-79-47H79V-21A21 21 0 0 0 79 21V47H-79V21A21 21 0 0 0-79-21ZM28-42V-31M28-5V5M28 31V42M-46 0H-8"/>',
    "power": '<path d="M16-76L-57 12H-8L-18 76L57-12H8Z"/>',
    "mobile": '<rect x="-44" y="-73" width="88" height="146" rx="17"/><path d="M-11 54H11M-18 14V6M0 14V-9M18 14V-25"/>',
    "wallet": '<path d="M-70-36L38-64V-37M66-10V-35H-70V56H66V30M72-9H32A20 20 0 0 0 32 31H72ZM36 11h1"/>',
    "gem": '<path d="M-78-20L-48-59H48L78-20L0 68ZM-78-20H78M-31-20L0-59L31-20L0 68Z"/>',
}


def fallback(category, name):
    art = {"free fire": "free-fire", "mobile legends": "mobile-legends"}.get(name.casefold())
    if art and category == "Games":
        return f"/web/art/{art}.svg"
    return "/api/provider-cover.svg?" + urlencode({"category": category[:80], "name": name[:120]})


def render(category, name):
    title = " ".join(name.split()) or "LIXAFA"
    seed = sha256((category + title).encode()).digest()
    color = PALETTE[seed[0] % len(PALETTE)]
    key = (category + " " + title).casefold()
    symbol = next((icon for word, icon in (
        ("chess", "chess"), ("pln", "power"), ("token", "power"), ("voucher", "ticket"),
        ("wallet", "wallet"), ("money", "wallet"), ("pulsa", "mobile"), ("data", "mobile"),
        ("game", "game")) if word in key), "gem")
    lines = wrap(title.upper(), width=13, break_on_hyphens=False, max_lines=3, placeholder="…")
    size = min(52, 378 // max(map(len, lines)))
    text = "".join(f'<text x="36" y="{133+(i-(len(lines)-1)/2)*(size+5)}">{escape(line)}</text>'
                   for i, line in enumerate(lines))
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="960" height="480" viewBox="0 0 480 240">
    <defs>
    <radialGradient id="bg" cx="83%" cy="45%" r="87%"><stop stop-color="{color}"/><stop offset=".62" stop-color="#191924"/><stop offset="1" stop-color="#0b0b11"/></radialGradient>
    <linearGradient id="foil" x2=".4" y2="1"><stop stop-color="white"/><stop offset=".48" stop-color="#fff3be"/><stop offset="1" stop-color="#e6a449"/></linearGradient>
    </defs>
    <rect width="480" height="240" fill="url(#bg)"/>
    <g fill="none" stroke="#fff" opacity=".18" transform="rotate(-30 380 120)">
    <ellipse cx="380" cy="120" rx="172" ry="79"/><ellipse cx="380" cy="120" rx="184" ry="87"/><circle cx="380" cy="120" r="115"/></g>
    <path fill="{color}" d="M36 30h49l-5 7H31zm55 0h13l-5 7H86zM318 240l162-44v44z"/>
    <g transform="translate(379 113) rotate(-12) scale(.92)" fill="#10111e" fill-opacity=".7" stroke="url(#foil)" stroke-width="10" stroke-linejoin="round" stroke-linecap="round">{SYMBOLS[symbol]}</g>
    <g font-family="Arial,sans-serif" font-weight="900" fill="white" font-size="{size}">{text}
    <text x="36" y="212" font-size="12" letter-spacing="4" fill="#ffe098">LIXAFA</text></g></svg>"""
