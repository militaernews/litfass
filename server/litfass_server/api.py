"""Telegram-authenticated JSON API for the management UI.

Mini App calls carry the raw initData in the X-Telegram-Init-Data header. It is checked
against the bot token (HMAC, as Telegram documents for Mini Apps) and never stored or
logged; only the verified user id reaches the handlers. The MilitärNews site instead
forwards its signed-in user's Telegram id with a shared secret (see `site_user`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from datetime import date
from urllib.parse import parse_qsl, unquote

from aiohttp import web

from litfass_server.feed import CATEGORIES, PLACEMENTS, VARIANTS
from litfass_server.pricing import ACTIVATION_STARS, BOOST_SECONDS, BOOST_STARS
from litfass_server.stats import deep_report, network_report, publisher_report, since, variants_of
from litfass_server.store import PUBLISHER_FIELDS, Store
from litfass_server.video import POST as VIDEO_POST

# Launch data older than this is refused, so a leaked initData stops working
MAX_AGE = 24 * 3600
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
LANG = re.compile(r"^[a-z]{2}(-[A-Za-z]{2})?$")
MAX_TEXT = {"title": 60, "body": 200, "cta": 30}
EDITABLE = ("url", "emoji", "video", "taskChat", "ab", "weight", "start", "end", "paused", "paid", "placements", "categories", "style")


def verify_init_data(raw: str | None, token: str, now: int | None = None) -> dict | None:
    """The verified initData (with `user` parsed), or None for a bad or stale signature."""
    if not raw or not token or not isinstance(raw, str):
        return None
    fields = dict(parse_qsl(raw, keep_blank_values=True))
    received = fields.pop("hash", "")
    if len(received) != 64 or any(c not in "0123456789abcdef" for c in received):
        return None
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return None
    try:
        auth_date = int(fields.get("auth_date", ""))
    except ValueError:
        return None
    if (now if now is not None else int(time.time())) - auth_date > MAX_AGE:
        return None
    try:
        user = json.loads(fields.get("user") or "null")
    except ValueError:
        return None
    if not isinstance(user, dict) or not isinstance(user.get("id"), int) or isinstance(user.get("id"), bool):
        return None
    fields["user"] = user
    return fields


def site_user(headers, site_token: str) -> dict | None:
    """A user vouched for by the MilitärNews site, server to server.

    The site signs users in itself (Telegram or Google) and forwards their id with a
    shared secret (`LITFASS_SITE_TOKEN`); without that secret configured, this path is off.
    Telegram accounts arrive with their Telegram id; other accounts with a stable
    negative id derived by the site, which never collides with a Telegram id.
    """
    given = headers.get("x-litfass-site-token") or ""
    if not site_token or not given or not hmac.compare_digest(given.encode(), site_token.encode()):
        return None
    raw = headers.get("x-litfass-uid") or ""
    if not re.fullmatch(r"-?[0-9]{1,16}", raw) or not 0 < abs(int(raw)) < 2**53:
        return None
    username = headers.get("x-litfass-username") or None
    if username is not None and not re.fullmatch(r"[A-Za-z0-9_]{4,32}", username):
        username = None
    # Percent-encoded by the site, since HTTP headers cannot carry every character of a name
    name = unquote(headers.get("x-litfass-name") or "")[:64]
    return {"user": {"id": int(raw), "first_name": name, "username": username}}


def authenticate(headers, token: str, site_token: str = "") -> dict | None:
    """Mini App launch data, or a user forwarded by the site; None when neither checks out."""
    return verify_init_data(headers.get("x-telegram-init-data"), token) or site_user(headers, site_token)


def _error(message: str, status: int = 400) -> web.Response:
    return web.json_response({"ok": False, "error": message}, status=status)


def _parse(data: dict, current: dict | None) -> tuple[dict, dict, str | None]:
    """Validate the editable fields and texts; returns (fields, texts, error)."""
    fields: dict = {}
    for key in EDITABLE:
        if key not in data:
            continue
        value = data[key]
        if key == "url":
            if not isinstance(value, str) or not value.startswith("https://") or " " in value:
                return {}, {}, "url must be an https link"
        elif key == "emoji":
            if value is not None and (not isinstance(value, str) or len(value) > 8):
                return {}, {}, "emoji is too long"
        elif key == "video":
            if value is not None and not (isinstance(value, str) and VIDEO_POST.match(value)):
                return {}, {}, "video must be a Telegram post link"
        elif key == "taskChat":
            if value is not None and (
                not isinstance(value, str)
                or not (re.fullmatch(r"@[A-Za-z0-9_]{4,}", value) or re.fullmatch(r"-?\d{6,}", value))
            ):
                return {}, {}, "task chat must be @username or a chat id"
        elif key == "ab":
            if value is None:
                value = {}
            if not isinstance(value, dict):
                return {}, {}, "A/B variant must be an object of strings"
            variant = {}
            for name, content in value.items():
                if name not in MAX_TEXT:
                    return {}, {}, f"unknown A/B variant field: {name}"
                if not isinstance(content, str) or not content.strip() or len(content) > MAX_TEXT[name]:
                    return {}, {}, f"ab.{name} is empty or too long"
                variant[name] = content
            value = variant
        elif key == "weight":
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1000:
                return {}, {}, "weight must be an integer between 0 and 1000"
        elif key in ("start", "end"):
            if value is not None:
                try:
                    value = date.fromisoformat(value).isoformat()
                except (TypeError, ValueError):
                    return {}, {}, f"{key} must be an ISO date"
        elif key in ("paused", "paid"):
            if not isinstance(value, bool):
                return {}, {}, f"{key} must be a boolean"
        elif key in ("placements", "categories"):
            allowed = PLACEMENTS if key == "placements" else CATEGORIES
            if not isinstance(value, list) or any(item not in allowed for item in value):
                return {}, {}, f"unknown {key}"
        elif key == "style":
            if not isinstance(value, dict):
                return {}, {}, "style must be an object"
            style = {}
            for name, colour in value.items():
                if name == "variant":
                    if colour not in VARIANTS:
                        return {}, {}, "unknown variant"
                elif name in ("background", "color", "accent"):
                    if not isinstance(colour, str) or not HEX.match(colour):
                        return {}, {}, f"{name} must be a #rrggbb colour"
                else:
                    return {}, {}, f"unknown style field: {name}"
                style[name] = colour
            value = {**(current or {}).get("style", {}), **style}
        fields["task_chat" if key == "taskChat" else key] = value

    texts: dict = {}
    if "text" in data:
        if not isinstance(data["text"], dict):
            return {}, {}, "text must be an object"
        for lang, text in data["text"].items():
            if not LANG.match(lang) or not isinstance(text, dict):
                return {}, {}, f"invalid language: {lang}"
            for field in ("title", "body", "cta"):
                value = text.get(field)
                if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT[field]:
                    return {}, {}, f"{lang}.{field} is empty or too long"
            texts[lang] = {field: text[field] for field in ("title", "body", "cta")}
        if "en" not in texts:
            return {}, {}, "text needs an en entry"
    return fields, texts, None


def campaign_report(store: Store, owner_id: int | None = None, today: date | None = None) -> list[dict]:
    """Per-advert totals and CTR for one advertiser (or every advert, for admins)."""
    today = today or date.today()
    empty = {"view": 0, "click": 0, "reward": 0}
    ads = store.list_ads()
    if owner_id is not None:
        ads = [ad for ad in ads if ad.get("created_by") == owner_id]
    # One grouped query per period instead of two per advert.
    ids = [ad["id"] for ad in ads]
    month_by_ad = store.totals(since(30, today), ad_ids=ids, by="ad_id") if ids else {}
    week_by_ad = store.totals(since(7, today), ad_ids=ids, by="ad_id") if ids else {}
    per_variant = store.variant_totals(since(30, today), ad_ids=ids) if ids else {}
    campaigns = []
    for ad in ads:
        month = month_by_ad.get(ad["id"], empty)
        week = week_by_ad.get(ad["id"], empty)
        variants = variants_of(ad["id"], ad, per_variant, result=True)
        campaigns.append(
            {
                "id": ad["id"],
                "title": (ad["text"].get("en") or {}).get("title") or ad["id"],
                "paid": bool(ad["paid"]),
                "paused": bool(ad["paused"]),
                "views": month["view"],
                "clicks": month["click"],
                "rewards": month["reward"],
                "views7": week["view"],
                "clicks7": week["click"],
                "ctr": round(month["click"] / month["view"] * 100, 1) if month["view"] else 0.0,
                **({"variants": variants} if variants else {}),
            }
        )
    return campaigns


async def handle(store: Store, admins: set[int], token: str, request: web.Request, site_token: str = "") -> web.Response:
    init = authenticate(request.headers, token, site_token)
    if init is None:
        return _error("unauthorized", 401)
    uid = init["user"]["id"]
    admin = uid in admins
    try:
        data = await request.json()
    except (ValueError, UnicodeDecodeError):
        data = {}
    if not isinstance(data, dict):
        return _error("invalid body")

    action = data.get("action")
    if action == "me":
        return web.json_response(
            {
                "ok": True,
                "user": {key: init["user"].get(key) for key in ("id", "first_name", "username")},
                "admin": admin,
                "stars": store.stars(uid),
                "earnings": sum(store.earnings(p["id"]) for p in store.publishers(None if admin else uid)),
            }
        )
    if action == "list_ads":
        ads = store.list_ads() if admin else [ad for ad in store.list_ads() if ad.get("created_by") == uid]
        return web.json_response({"ok": True, "ads": ads})
    if action == "publishers":
        return web.json_response({"ok": True, "publishers": store.publishers(None if admin else uid)})
    if action == "stats":
        days = data.get("days", 30)
        if days not in (7, 30, 90):
            days = 30
        return web.json_response(
            {
                "ok": True,
                "stats": deep_report(store, days, None if admin else uid),
                "campaigns": campaign_report(store, None if admin else uid),
            }
        )
    if action == "get_ad":
        ad = store.get_ad(str(data.get("id", "")))
        if not ad or (not admin and ad.get("created_by") != uid):
            return _error("not found", 404)
        return web.json_response({"ok": True, "ad": ad})
    if action == "boost_ad":
        ad = store.get_ad(str(data.get("id", "")))
        if not ad or (not admin and ad.get("created_by") != uid):
            return _error("not found", 404)
        if not store.spend_stars(uid, BOOST_STARS):
            return _error("not enough Stars", 402)
        store.update_ad(ad["id"], boosted_until=int(time.time()) + BOOST_SECONDS)
        return web.json_response({"ok": True, "stars": store.stars(uid)})
    if action == "set_publisher":
        publisher = store.get_publisher(int(data.get("id", 0) or 0))
        if not publisher or (not admin and publisher["owner_id"] != uid):
            return _error("forbidden" if publisher else "not found", 403 if publisher else 404)
        owner_fields = {"name", "kind", "categories", "allow_free", "price_per_click", "boost_only"}
        allowed = set(PUBLISHER_FIELDS) if admin else owner_fields
        updates: dict = {}
        for key in PUBLISHER_FIELDS:
            if key not in data:
                continue
            if key not in allowed:
                return _error(f"{key} can only be changed by an admin", 403)
            value = data[key]
            if key in ("blocked", "allow_free", "boost_only"):
                if isinstance(value, bool):
                    value = int(value)
                elif isinstance(value, int) and value in (0, 1):
                    pass
                else:
                    return _error(f"{key} must be a boolean")
            elif key == "price_per_click":
                if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1000:
                    return _error("price_per_click must be an integer between 1 and 1000")
            elif key == "audience_size":
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 10**9:
                    return _error("audience_size must be a non-negative integer")
            elif key == "name":
                if not isinstance(value, str) or not value.strip() or len(value) > 80:
                    return _error("name must be a non-empty string of at most 80 characters")
                value = value.strip()
            elif key == "kind":
                if not isinstance(value, str) or not value:
                    return _error("kind must be a string")
            elif key == "categories":
                if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                    return _error("categories must be a list of strings")
            updates[key] = value
        store.update_publisher(publisher["id"], **updates)
        return web.json_response({"ok": True})

    if action == "create_ad":
        fields, texts, error = _parse(data, None)
        if error:
            return _error(error)
        if "url" not in fields or "en" not in texts:
            return _error("url and an en text are required")
        paid = bool(fields.get("paid", False))
        if paid and store.stars(uid) < ACTIVATION_STARS:
            return _error("not enough Stars", 402)
        ad_id = store.create_ad(fields.pop("url"), uid)
        try:
            if fields:
                store.update_ad(ad_id, **fields)
            for lang, text in texts.items():
                store.set_text(ad_id, lang, **text)
        except ValueError:
            store.delete_ad(ad_id)
            return _error("invalid advert fields")
        if paid and not store.spend_stars(uid, ACTIVATION_STARS):
            store.delete_ad(ad_id)
            return _error("not enough Stars", 402)
        return web.json_response({"ok": True, "id": ad_id})

    ad_id = str(data.get("id", ""))
    ad = store.get_ad(ad_id)
    if not ad:
        return _error("not found", 404)
    if not admin and ad.get("created_by") != uid:
        return _error("forbidden", 403)

    if action == "update_ad":
        fields, texts, error = _parse(data, ad)
        if error:
            return _error(error)
        if fields.get("paid") and not ad["paid"] and not store.spend_stars(uid, ACTIVATION_STARS):
            return _error("not enough Stars", 402)
        if fields:
            store.update_ad(ad_id, **fields)
        if "text" in data:
            for lang in list(ad["text"]):
                store.delete_text(ad_id, lang)
            for lang, text in texts.items():
                store.set_text(ad_id, lang, **text)
        return web.json_response({"ok": True})
    if action == "delete_ad":
        store.delete_ad(ad_id)
        return web.json_response({"ok": True})
    return _error("unknown action")
