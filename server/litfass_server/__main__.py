"""Runs the management bot and the feed server in one process.

Environment: LITFASS_TOKEN (the bot token), LITFASS_ADMIN_IDS (comma-separated Telegram user ids),
LITFASS_PUBLIC_URL (where the feed server is reachable from outside, without a trailing slash),
LITFASS_DB (SQLite file, default data/litfass.db), LITFASS_PORT (default 3792) and LITFASS_STATS_TOKEN
(a secret that unlocks GET /v1/admin/stats for admin dashboards; unset disables it),
LITFASS_SITE_TOKEN (shared with the MilitärNews site, which forwards its signed-in users; unset
disables that path) and LITFASS_CHANNEL_ID (channel for admin advert posts; falls back to
CHANNEL_MAIN and is unset by default, which disables the channel advert flow).
"""

from __future__ import annotations

import asyncio
import logging
import os

from aiohttp import web
from telegram import BotCommand, Update
from telegram.ext import Application

from litfass_server.bot import Ctx, register_handlers
from litfass_server.store import Store
from litfass_server.web import make_app

logging.basicConfig(format="%(asctime)s %(levelname)-5s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("litfass")

COMMANDS = [
    BotCommand("menu", "Main menu"),
    BotCommand("register", "Show adverts in your site, bot or channel"),
    BotCommand("mine", "Your placements and feed URLs"),
    BotCommand("campaigns", "Your adverts and CTR"),
    BotCommand("stats", "How your campaigns are doing"),
    BotCommand("stars", "Buy Stars for paid campaigns"),
    BotCommand("digest", "Daily summary"),
    BotCommand("post", "Post a live advert in this chat"),
    BotCommand("support", "Contact support"),
    BotCommand("cancel", "Stop the current input"),
]


async def main() -> None:
    token = os.environ["LITFASS_TOKEN"]
    admins = {int(part) for part in os.getenv("LITFASS_ADMIN_IDS", "").split(",") if part.strip()}
    public_url = os.environ["LITFASS_PUBLIC_URL"].rstrip("/")
    channel_raw = os.getenv("LITFASS_CHANNEL_ID") or os.getenv("CHANNEL_MAIN")
    channel_id = int(channel_raw.strip()) if channel_raw and channel_raw.strip() else None
    store = Store(os.getenv("LITFASS_DB", "data/litfass.db"))

    app = Application.builder().token(token).build()
    app.bot_data["litfass"] = Ctx(store, admins, public_url, channel_id)
    register_handlers(app)

    runner = web.AppRunner(
        make_app(
            store,
            app.bot,
            public_url,
            os.getenv("LITFASS_STATS_TOKEN", ""),
            token,
            admins,
            os.getenv("LITFASS_SITE_TOKEN", ""),
        ),
        access_log=None,
    )
    async with app:
        await app.bot.set_my_commands(COMMANDS)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.getenv("LITFASS_PORT", "3792"))).start()
        await app.start()
        await app.updater.start_polling(allowed_updates=Update.ALL_TYPES)
        logger.info("litfass running with %d admin(s)", len(admins))
        try:
            await asyncio.Event().wait()
        finally:
            await app.updater.stop()
            await app.stop()
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
