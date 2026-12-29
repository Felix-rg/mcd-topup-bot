"""Shared customer footer for the shop and server-rendered public pages."""
import re
from html import escape
from pathlib import Path
from string import Template

WEB = Path(__file__).resolve().parents[2] / "web"
_FOOTER = Template((WEB / "footer.html").read_text(encoding="utf-8"))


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
        contact=contact, root="" if home else "/",
        tracking='data-bs-toggle="modal" data-bs-target="#modalCekPesanan"' if home else "",
    )


def storefront_html():
    return (WEB / "index.html").read_text(encoding="utf-8").replace("<!-- STORE_FOOTER -->", store_footer())
