"""Shared customer footer for the shop and server-rendered public pages."""
import re
from html import escape
from pathlib import Path
from string import Template

WEB = Path(__file__).resolve().parents[2] / "web"
_FOOTER = Template((WEB / "footer.html").read_text(encoding="utf-8"))


def telegram_username(value):
    match = re.fullmatch(r"(?:(?:https://)?t\.me/|@)?([A-Za-z][A-Za-z0-9_]{4,31})/?",
                         value.strip(), re.IGNORECASE | re.ASCII)
    return match[1] if match else ""


def whatsapp_number(value):
    number = re.sub(r"[\s()-]", "", value)
    number = re.sub(r"^(?:\+62|0)", "62", number)
    return number if re.fullmatch(r"628[0-9]{8,11}", number) else ""


def support_channels(values, default_telegram):
    return {
        "support_telegram": telegram_username(values.get("support_telegram", default_telegram) or ""),
        "support_whatsapp": whatsapp_number(values.get("support_whatsapp") or ""),
    }


def support_buttons(site, *, compact=False):
    """Home links wait for site settings. Other pages work without JavaScript."""
    links = []
    if not compact:
        links.append(
            '<a class="lx-channel lx-care" href="/#bantuan" data-care-open>'
            '<span>LIXAFA Care<small>Chat langsung di website</small></span></a>'
        )
    for key, title, url, clean in (
        ("whatsapp", "WhatsApp", "https://wa.me/", whatsapp_number),
        ("telegram", "Telegram", "https://t.me/", telegram_username),
    ):
        target = clean((site or {}).get("support_" + key) or "")
        if site is not None and not target:
            continue
        destination = f'href="{url}{target}"' if target else 'hidden'
        detail = ("+62 " + target[2:] if key == "whatsapp" else "@" + target) if target else ""
        label = f'aria-label="{title} LIXAFA"' if compact else ""
        content = "" if compact else f'<span>{title}<small>{detail}</small></span>'
        links.append(
            f'<a class="lx-channel lx-{key}" data-channel="{key}" {destination} '
            f'target="_blank" rel="noopener noreferrer" title="Buka {title}" {label}>{content}</a>'
        )
    return '<div class="lx-support-links">' + "".join(links) + '</div>'


def store_footer(site=None):
    home = site is None
    site = site or {}
    email = site.get("support_email") or ""
    contact = '<a id="storeSupport" hidden></a>'
    if re.fullmatch(r"[^\s@?]+@[^\s@?]+\.[^\s@?]+", email):
        contact = f'<a id="storeSupport" href="mailto:{escape(email)}">{escape(email)}</a>'
    return _FOOTER.substitute(
        brand=escape(site.get("site_name") or "LIXAFA"),
        logo=escape(site.get("logo_url") or "/web/lixafa.webp"),
        tagline=escape(site.get("footer_text") or "Top up game & produk digital dengan pembayaran praktis dan status pesanan yang jelas."),
        contact=contact + support_buttons(None if home else site, compact=True), root="" if home else "/",
        tracking='data-bs-toggle="modal" data-bs-target="#modalCekPesanan"' if home else "",
    )


def storefront_html():
    page = (WEB / "index.html").read_text(encoding="utf-8")
    return page.replace("<!-- SUPPORT_CHANNELS -->", support_buttons(None)).replace(
        "<!-- STORE_FOOTER -->", store_footer()
    )
