"""Builds a publisher's feed: the live adverts whose categories fit the publisher's content."""

from __future__ import annotations

from datetime import date, datetime, timezone

from litfass_server.store import Store
from litfass_server.video import resolve

CATEGORIES: dict[str, str] = {
    "news": "📰 News",
    "military": "🎖 Military",
    "politics": "🏛 Politics",
    "gaming": "🎮 Gaming",
    "tech": "💻 Tech",
    "humor": "😂 Humor",
    "community": "💬 Community",
    "education": "📚 Education",
}

KINDS: dict[str, str] = {
    "web": "🌐 Website / Mini App",
    "bot": "🤖 Telegram bot",
    "channel": "📢 Channel / group",
}

PLACEMENTS: dict[str, str] = {
    "rewarded": "🎁 Rewarded",
    "banner": "🪧 Banner",
    "chat": "💬 Chat message",
}

VARIANTS: dict[str, str] = {"card": "Card", "banner": "Banner", "poster": "Poster"}

STYLE_PRESETS: dict[str, dict[str, str]] = {
    "radar": {"background": "#0c3a6b", "color": "#e6f6ff", "accent": "#2ec5ff"},
    "olive": {"background": "#4b5320", "color": "#f4ecd8", "accent": "#e8c547"},
    "night": {"background": "#14161a", "color": "#f5f5f5", "accent": "#e5484d"},
    "paper": {"background": "#f4ecd8", "color": "#1d1d1b", "accent": "#9c2f2f"},
    "alert": {"background": "#ffd60a", "color": "#111111", "accent": "#d00000"},
    "sky": {"background": "#229ed9", "color": "#ffffff", "accent": "#ffffff"},
}


def variant_for(ad: dict, day: str) -> str:
    """The A/B creative served for `ad` on UTC `day`, matching the TypeScript and Python packages."""
    value = f"{ad['id']}:{day}".encode("utf-8")
    hash_value = 0x811C9DC5
    for byte in value:
        hash_value ^= byte
        hash_value = (hash_value * 0x01000193) & 0xFFFFFFFF
    return "b" if hash_value % 2 else "a"


def ad_variant(ad: dict, day: str) -> str | None:
    """The A/B variant for counting an event, or None for adverts without an alternate creative."""
    return variant_for(ad, day) if ad.get("ab") else None


def fits(ad: dict, publisher: dict) -> bool:
    """An advert without categories runs everywhere; a publisher without categories takes every advert."""
    return not ad["categories"] or not publisher["categories"] or bool(set(ad["categories"]) & set(publisher["categories"]))


def is_live(ad: dict, today: date) -> bool:
    return (
        not ad["paused"]
        and ad["weight"] > 0
        and "en" in ad["text"]
        and (not ad["start"] or date.fromisoformat(ad["start"]) <= today)
        and (not ad["end"] or today < date.fromisoformat(ad["end"]))
    )


def public_ad(ad: dict, public_url: str, now: datetime | None = None) -> dict:
    """The advert in the litfass feed format (the same one the web and Python packages read)."""
    moment = now or datetime.now(timezone.utc)
    url = ad["url"]
    track = ad.get("track_id")
    if track:
        joiner = "&" if "?" in url else "?"
        url = f"{url}{joiner}ltf={track}&utm_source=litfass&utm_campaign={track}"
    item: dict = {
        "id": ad["id"],
        "url": url,
        "trackId": track,
        "boosted": ad.get("boosted_until", 0) > moment.timestamp(),
        "weight": ad["weight"],
        "text": ad["text"],
    }
    for field in ("emoji", "start", "end"):
        if ad[field]:
            item[field] = ad[field]
    if ad["image_file_id"]:
        item["image"] = f"{public_url}/v1/media/{ad['id']}?v={ad['image_rev']}"
    if ad.get("video"):
        media = resolve(ad["video"])
        if media:
            item["video"] = media[0]
            item["videoKind"] = media[1]
    if ad.get("task_chat"):
        item["task"] = {"type": "join", "chat": ad["task_chat"]}
    if ad["placements"]:
        item["placements"] = ad["placements"]
    if ad["categories"]:
        item["categories"] = ad["categories"]
    if ad["style"]:
        item["style"] = ad["style"]
    primary = ad["text"].get("en")
    variant = ad.get("ab") or {}
    if primary and isinstance(variant, dict) and any(
        isinstance(variant.get(field), str) and variant[field].strip() for field in ("title", "body", "cta")
    ):
        item["ab"] = {
            field: variant[field] if isinstance(variant.get(field), str) and variant[field].strip() else primary[field]
            for field in ("title", "body", "cta")
        }
    return item


def eligible(ad: dict, publisher: dict, now: datetime | None = None) -> bool:
    """Whether the advert may run on the placement at this moment."""
    moment = now or datetime.now(timezone.utc)
    return (
        fits(ad, publisher)
        and is_live(ad, moment.date())
        and (ad["paid"] or publisher["allow_free"])
        and (not publisher.get("boost_only") or ad.get("boosted_until", 0) > moment.timestamp())
    )


def build_feed(store: Store, publisher: dict, public_url: str, now: datetime | None = None) -> dict:
    moment = now or datetime.now(timezone.utc)
    ads = [public_ad(ad, public_url, moment) for ad in store.list_ads() if eligible(ad, publisher, moment)]
    ads.sort(key=lambda ad: (ad["boosted"], ad["weight"]), reverse=True)
    return {"version": 1, "ads": ads}
