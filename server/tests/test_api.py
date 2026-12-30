"""The Telegram-authenticated management API: signature, roles and adverts."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import date
from urllib.parse import urlencode

from litfass_server.api import handle, site_user, verify_init_data
from litfass_server.feed import build_feed
from litfass_server.pricing import ACTIVATION_STARS, CLICK_STARS
from litfass_server.store import Store

TOKEN = "test-token"


def signed(uid: int = 42, when: int | None = None) -> str:
    fields = {"user": json.dumps({"id": uid, "first_name": "Ada"}), "auth_date": str(when or int(time.time()))}
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


class Request:
    def __init__(self, body: dict, init_data: str = "") -> None:
        self.headers = {"x-telegram-init-data": init_data}
        self.body = body

    async def json(self) -> dict:
        return self.body


async def call(store: Store, body: dict, init_data: str = signed(), admins: set[int] = {42}):
    return await handle(store, admins, TOKEN, Request(body, init_data))


def test_init_data_signature_and_age() -> None:
    assert verify_init_data(signed(), TOKEN) is not None
    assert verify_init_data(signed(), "other-token") is None
    assert verify_init_data(signed(when=int(time.time()) - 25 * 3600), TOKEN) is None
    assert verify_init_data("", TOKEN) is None


async def test_roles() -> None:
    store = Store(":memory:")
    assert (await call(store, {"action": "me"})).status == 200
    assert (await call(store, {"action": "me"}, "")).status == 401
    assert (await call(store, {"action": "list_ads"}, signed(7))).status == 200
    result = await call(store, {"action": "create_ad", "url": "https://t.me/x", "text": {"en": {"title": "T", "body": "B", "cta": "Go"}}}, signed(7))
    assert result.status == 200
    ad_id = json.loads(result.text)["id"]
    assert (await call(store, {"action": "delete_ad", "id": ad_id}, signed(8))).status == 403


async def test_ad_crud_and_validation() -> None:
    store = Store(":memory:")
    body = {"action": "create_ad", "url": "https://t.me/x", "text": {"en": {"title": "T", "body": "B", "cta": "Go"}}}
    response = await call(store, body)
    assert response.status == 200
    ad_id = json.loads(response.text)["id"]

    response = await call(store, {"action": "list_ads"})
    assert json.loads(response.text)["ads"][0]["text"]["en"]["title"] == "T"

    response = await call(
        store,
        {"action": "update_ad", "id": ad_id, "paused": False, "categories": ["news"], "weight": 3},
    )
    assert response.status == 200
    ads = json.loads((await call(store, {"action": "list_ads"})).text)["ads"]
    assert not ads[0]["paused"] and ads[0]["weight"] == 3

    response = await call(store, dict(body, url="http://x"))
    assert response.status == 400
    response = await call(store, {"action": "update_ad", "id": ad_id, "style": {"background": "red"}})
    assert response.status == 400

    assert (await call(store, {"action": "delete_ad", "id": ad_id})).status == 200
    assert json.loads((await call(store, {"action": "list_ads"})).text)["ads"] == []


async def test_publishers_only_admins_can_block_and_fields_are_validated() -> None:
    store = Store(":memory:")
    publisher = store.create_publisher(7, "Chat", "channel", ["news"])
    body = {"action": "set_publisher", "id": publisher["id"], "blocked": True}
    assert (await call(store, body, signed(7))).status == 403
    assert store.get_publisher(publisher["id"])["blocked"] == 0
    assert (await call(store, body, signed(7), admins={42})).status == 403
    assert (await call(store, body, signed(42))).status == 200
    assert store.get_publisher(publisher["id"])["blocked"] == 1
    assert (await call(store, {"action": "set_publisher", "id": publisher["id"], "blocked": False}, signed(42))).status == 200
    assert store.get_publisher(publisher["id"])["blocked"] == 0
    # Owners may change their own rules, but invalid values are refused.
    assert (await call(store, {"action": "set_publisher", "id": publisher["id"], "price_per_click": 0}, signed(7))).status == 400
    assert (await call(store, {"action": "set_publisher", "id": publisher["id"], "price_per_click": 3, "allow_free": False}, signed(7))).status == 200
    saved = store.get_publisher(publisher["id"])
    assert saved["price_per_click"] == 3 and saved["allow_free"] == 0


async def test_task_chat_is_stored_and_english_text_cannot_be_removed() -> None:
    store = Store(":memory:")
    body = {
        "action": "create_ad",
        "url": "https://t.me/x",
        "taskChat": "@examplechannel",
        "text": {
            "en": {"title": "T", "body": "B", "cta": "Go"},
            "de": {"title": "T", "body": "B", "cta": "Los"},
        },
    }
    response = await call(store, body)
    assert response.status == 200
    ad_id = json.loads(response.text)["id"]
    assert store.get_ad(ad_id)["task_chat"] == "@examplechannel"
    assert (await call(store, {"action": "update_ad", "id": ad_id, "text": {"de": {"title": "T", "body": "B", "cta": "Los"}}})).status == 400
    assert "en" in store.get_ad(ad_id)["text"]
    assert (await call(store, {"action": "update_ad", "id": ad_id, "video": "https://cdn.example/x.mp4"})).status == 400


async def test_ab_variant_validation_and_clearing() -> None:
    store = Store(":memory:")
    body = {
        "action": "create_ad",
        "url": "https://t.me/x",
        "ab": {"title": "Alt", "body": "Alt body", "cta": "Alt go"},
        "text": {"en": {"title": "T", "body": "B", "cta": "Go"}},
    }
    response = await call(store, body)
    assert response.status == 200
    ad_id = json.loads(response.text)["id"]
    assert store.get_ad(ad_id)["ab"] == {"title": "Alt", "body": "Alt body", "cta": "Alt go"}
    assert (await call(store, {"action": "update_ad", "id": ad_id, "ab": {"title": "Only"}})).status == 200
    assert store.get_ad(ad_id)["ab"] == {"title": "Only"}
    assert (await call(store, {"action": "update_ad", "id": ad_id, "ab": {"title": ""}})).status == 400
    assert (await call(store, {"action": "update_ad", "id": ad_id, "ab": {"image": "x"}})).status == 400
    assert (await call(store, {"action": "update_ad", "id": ad_id, "ab": {"title": "x" * 61}})).status == 400
    assert (await call(store, {"action": "update_ad", "id": ad_id, "ab": None})).status == 200
    assert store.get_ad(ad_id)["ab"] == {}


async def test_stars_and_free_opt_in() -> None:
    store = Store(":memory:")
    publisher = store.create_publisher(7, "Chat", "channel", [])
    body = {
        "action": "create_ad",
        "url": "https://t.me/x",
        "paid": True,
        "text": {"en": {"title": "Paid", "body": "B", "cta": "Go"}},
    }
    assert (await call(store, body)).status == 402
    assert store.credit_stars(42, 100, "charge-1") is True
    assert store.credit_stars(42, 100, "charge-1") is False
    assert (await call(store, body)).status == 200
    assert store.stars(42) == 100 - ACTIVATION_STARS

    ad_id = next(ad["id"] for ad in store.list_ads() if ad["paid"])
    store.update_ad(ad_id, paused=False)
    free_id = store.create_ad("https://t.me/free")
    store.update_ad(free_id, paused=False)
    store.set_text(free_id, "en", "Free", "B", "Go")
    assert len(build_feed(store, publisher, "https://ads.example")["ads"]) == 2
    store.update_publisher(publisher["id"], allow_free=False)
    publisher = store.get_publisher(publisher["id"])
    assert [ad["id"] for ad in build_feed(store, publisher, "https://ads.example")["ads"]] == [ad_id]

    assert store.charge_click(ad_id, publisher["id"], CLICK_STARS) is True
    assert store.stars(42) == 100 - ACTIVATION_STARS - CLICK_STARS
    assert store.earnings(publisher["id"]) == CLICK_STARS
    assert store.charge_click(free_id, publisher["id"], CLICK_STARS) is True
    assert store.earnings(publisher["id"]) == CLICK_STARS


def test_task_reward_once_per_user_and_day() -> None:
    store = Store(":memory:")
    ad = store.create_ad("https://t.me/x")
    assert store.mark_task("2026-11-28", ad, 7) is True
    assert store.mark_task("2026-11-28", ad, 7) is False
    assert store.task_done("2026-11-28", ad, 7) is True
    assert store.task_done("2026-11-29", ad, 7) is False


async def test_campaign_report_includes_ab_variants() -> None:
    store = Store(":memory:")
    result = await call(
        store,
        {
            "action": "create_ad",
            "url": "https://t.me/x",
            "ab": {"title": "Alt", "body": "Alt body", "cta": "Alt go"},
            "text": {"en": {"title": "Campaign", "body": "B", "cta": "Go"}},
        },
    )
    ad_id = json.loads(result.text)["id"]
    today = date.today().isoformat()
    store.count(today, ad_id, 1, "view", 10, variant="a")
    store.count(today, ad_id, 1, "click", 2, variant="a")
    store.count(today, ad_id, 1, "view", 8, variant="b")
    store.count(today, ad_id, 1, "click", 4, variant="b")
    stats = json.loads((await call(store, {"action": "stats"})).text)
    campaign = stats["campaigns"][0]
    assert campaign["variants"]["a"] == {"views": 10, "clicks": 2, "rewards": 0, "ctr": 20.0}
    assert campaign["variants"]["b"] == {"views": 8, "clicks": 4, "rewards": 0, "ctr": 50.0}


async def test_campaign_report() -> None:
    store = Store(":memory:")
    store.credit_stars(42, 20, "charge")
    result = await call(
        store,
        {"action": "create_ad", "url": "https://t.me/x", "paid": True, "text": {"en": {"title": "Campaign", "body": "B", "cta": "Go"}}},
    )
    ad_id = json.loads(result.text)["id"]
    # The report covers the last 30 days, so count on today rather than a fixed date.
    today = date.today().isoformat()
    store.count(today, ad_id, 1, "view", 10)
    store.count(today, ad_id, 1, "click", 2)
    stats = json.loads((await call(store, {"action": "stats"})).text)
    campaign = stats["campaigns"][0]
    assert campaign["views"] == 10 and campaign["clicks"] == 2 and campaign["ctr"] == 20.0
    me = json.loads((await call(store, {"action": "me"})).text)
    assert me["stars"] == 20 - ACTIVATION_STARS


class SiteRequest:
    def __init__(self, body: dict, headers: dict) -> None:
        self.headers = headers
        self.body = body

    async def json(self) -> dict:
        return self.body


def site_headers(uid: str = "77", token: str = "site-secret", **extra: str) -> dict:
    return {"x-litfass-site-token": token, "x-litfass-uid": uid, **extra}


def test_site_user_needs_the_shared_secret_and_a_numeric_id() -> None:
    assert site_user(site_headers(), "site-secret")["user"]["id"] == 77
    assert site_user(site_headers(), "") is None
    assert site_user(site_headers(token="wrong"), "site-secret") is None
    assert site_user(site_headers(uid="abc"), "site-secret") is None
    assert site_user(site_headers(uid="0"), "site-secret") is None
    assert site_user(site_headers(uid="-0"), "site-secret") is None
    # Accounts without Telegram (Google) arrive with a negative id derived by the site
    assert site_user(site_headers(uid="-123456789012"), "site-secret")["user"]["id"] == -123456789012
    assert site_user(site_headers(uid=str(-(2**53))), "site-secret") is None
    assert site_user(site_headers(uid="--5"), "site-secret") is None
    assert site_user({"x-litfass-uid": "77"}, "site-secret") is None
    named = site_user(site_headers(**{"x-litfass-username": "bad name!"}), "site-secret")
    assert named["user"]["username"] is None
    named = site_user(site_headers(**{"x-litfass-username": "good_name"}), "site-secret")
    assert named["user"]["username"] == "good_name"
    named = site_user(site_headers(**{"x-litfass-name": "Jos%C3%A9%20%F0%9F%9B%B0"}), "site-secret")
    assert named["user"]["first_name"] == "José 🛰"


async def test_site_forwarded_user_reaches_the_api() -> None:
    store = Store(":memory:")
    ok = await handle(store, {42}, TOKEN, SiteRequest({"action": "me"}, site_headers()), "site-secret")
    assert ok.status == 200
    me = json.loads(ok.text)
    assert me["user"]["id"] == 77 and me["admin"] is False
    admin = await handle(store, {77}, TOKEN, SiteRequest({"action": "me"}, site_headers()), "site-secret")
    assert json.loads(admin.text)["admin"] is True
    # Without a configured secret the site path is closed.
    closed = await handle(store, {42}, TOKEN, SiteRequest({"action": "me"}, site_headers()))
    assert closed.status == 401
    # Mini App launch data keeps working alongside it.
    assert (await call(store, {"action": "me"})).status == 200
