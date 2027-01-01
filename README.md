<p align="center"><img src="brand/social.png" alt="litfass: house adverts for web games, Mini Apps and Telegram bots" width="720"></p>

# litfass

House adverts for web games, Telegram Mini Apps, bots and channels. A _Litfaßsäule_ is the round
advertising pillar on German streets. Like the pillar, litfass only shows posters you put up yourself:
your channels, other projects, partners.

litfass lives in its own repository at
[militaernews/litfass](https://github.com/militaernews/litfass). The manager is a page of the
MilitärNews site at `/litfass`.

- **No ad network, no tracking.** Statistics are daily totals per advert, placement and A/B variant. No IP addresses,
  user ids or cookies, and no access log on the feed server.
- **Managed in Telegram or on the site.** Create and style adverts in [@litfass_advertisement_bot](https://t.me/litfass_advertisement_bot)
  or on the site's `/litfass` page after signing in with Telegram.
  Anyone can register a placement (website, Mini App, bot, channel), pick the content it publishes and get
  a feed that only carries adverts for that content.
- **One feed format** for the web (`@militaernews/litfass`, TypeScript) and for bots (`litfass`, Python).
- **Labelled as adverts.** German law (§ 6 DDG, § 5a UWG) requires adverts to be recognisable as such,
  so the renderers add "Anzeige" by default.

| Folder          | What it is                                                                                                                                   |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `src/`, `dist/` | Web package: parse, pick (placement, schedule, weight, boost, categories, deterministic A/B), render with styles, report events |
| `python/`       | Python package for bots: the same feed and picking rules rendered as Telegram messages, frequency caps, event reports |
| `server/`       | Management bot plus feed server (python-telegram-bot, aiohttp, SQLite)                                                                       |
| `brand/`        | Logo and social image, drawn from `brand/brand.json` with the brand generator in [militaernews/tools](https://github.com/militaernews/tools) |

## The bot

**Everyone**

- `/register`: name your placement, choose where the ads appear and which content you publish. You get a
  feed URL. Keep it to yourself, because it identifies your placement in the statistics.
- `/mine`: your placements. Change their content, rename them, get a new key, delete them, see their stats.
- `/stats`: views, clicks (and click rate) and completed rewarded views for the last 7 and 30 days, a
  14-day sparkline, and the numbers per advert.

**Admins** (`LITFASS_ADMIN_IDS`)

- `/newad`, `/ads`: the link, texts per language, emoji or image, content categories, placements
  (rewarded, banner, chat), weight, schedule, and a style: colour presets (radar, olive, night, paper,
  alert, sky) or your own colours, as a card, banner or poster. New adverts start paused.
- `/publishers`: every placement, with block/unblock.
- `/stats` and the 📊 button on each advert: the same overview, broken down per placement.
- `/add_advertisement`: build a post for the destination channel (`LITFASS_CHANNEL_ID`, falling back
  to `CHANNEL_MAIN`): photo, video or GIF (or `/skip` for text only), formatted text, optional inline
  button, preview, then `/save` posts it to the channel and pins it. `/cancel` discards the draft.

Video post links, join tasks, A/B creatives, Stars activation and click pricing, boosts and
boost-only placements are managed through the server API and the site's `/litfass` page.

Matching: an advert without categories runs everywhere, a placement without categories takes every
advert, otherwise they must share a category.

The bot speaks English and German, following the user's Telegram language. Its texts live in
`server/res/strings/en.json` and `de.json` (loaded with [ptb-kit](https://github.com/militaernews/ptb-kit));
another language is one more JSON file there, and keys it leaves out fall back to English.

## Feed format

```json
{
	"version": 1,
	"ads": [
		{
			"id": "channel",
			"emoji": "📰",
			"url": "https://t.me/yourchannel",
			"placements": ["rewarded", "banner", "chat"],
			"categories": ["news", "military"],
			"weight": 2,
			"start": "2026-12-01",
			"end": "2027-01-07",
			"style": {
				"variant": "card",
				"background": "#0c3a6b",
				"color": "#e6f6ff",
				"accent": "#2ec5ff"
			},
			"text": {
				"en": { "title": "Our channel", "body": "Daily updates.", "cta": "Open" },
				"de": { "title": "Unser Kanal", "body": "Täglich aktuell.", "cta": "Öffnen" }
			}
		}
	]
}
```

`id`, `url` (https only) and an `en` text are required. Invalid adverts are dropped, so one typo doesn't
take down the whole feed, and style values that aren't plain colours are ignored. See
[`feed.schema.json`](feed.schema.json). A bundled feed in this format works without any server.

Optional fields:

- `video` and `videoKind` (`video` or `gif`): playable media resolved by the server from a Telegram
  channel post; the manager API rejects direct media links. The bot's `send_ad` sends it as a video or
  animation.
- `task`: `{ "type": "join", "chat": "@channel" }`. The placement verifies membership through
  `POST /v1/task/verify` before counting the reward.
- `boosted`: set by the server while a paid boost is active. Both picker libraries count boosted
  adverts `BOOST_MULTIPLIER` (3) times their weight, and server feeds list boosted adverts first.
  Placements with `boost_only` only receive boosted adverts.
- `ab`: an alternate English creative `{ "title", "body", "cta" }`. Pickers pick A or B
  deterministically per advert and UTC day (FNV-1a of `id:YYYY-MM-DD`), so every viewer of a placement
  sees the same creative for the day without tracking; other languages stay as they are. The feed
  builder merges partial manager input with `text.en`, and the schema requires a complete object in a
  feed. Events and join rewards are counted under the day's variant as well, and the statistics
  reports show views, clicks and click rate for A and B separately.
- `trackId`: the server's tracking id; its feed URL carries appended `ltf` and UTM parameters.

## Server API

| Request                      | What it does                                                                                                                                         |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /v1/feed/<key>`         | The placement's live feed, matched to its content and placement rules (paid/allow_free, boost_only, schedule); boosted first, cached 5 min (CORS open) |
| `POST /v1/event/<key>`       | `{ ad, event }` or `{ events: [...] }` with `view`, `click` or `reward`; only live adverts allowed on the placement count, paid clicks charge the placement's `price_per_click`, at most 600 events a minute per key |
| `GET /v1/stats/<key>`        | The placement's own numbers: totals for 7 and 30 days, each of the last 30 days, per advert (with an A/B breakdown when a second text is set)        |
| `POST /v1/task/verify`       | Verifies a join task through the bot and counts the reward once per user and day (needs the placement key and user auth)                             |
| `GET /v1/video?url=<post>`   | Resolves a Telegram channel post link to `{ url, kind }` media, cached 5 min (CORS open)                                                             |
| `GET /v1/admin/stats`        | The whole network (every advert and placement); needs `Authorization: Bearer <LITFASS_STATS_TOKEN>`                                                  |
| `GET /v1/media/<ad>`         | An advert's image (uploaded to the bot as a photo)                                                                                                   |

Routes also answer under `/litfass/…` for reverse proxies that keep the prefix.

## Web

Released versions install from the GitHub releases of this repository (tags `v…`):

```sh
bun add https://github.com/militaernews/litfass/releases/download/v0.3.2/militaernews-litfass-0.3.2.tgz
```

```ts
import {
	createReporter,
	eventUrl,
	fetchFeed,
	injectAdStyles,
	pickAd,
	renderAd,
	rewardedCountdown
} from '@militaernews/litfass';

const feed = await fetchFeed(FEED_URL, { fallback: bundledFeed });
const reporter = createReporter(eventUrl(FEED_URL));

const ad = pickAd(feed, { placement: 'banner' });
if (ad) {
	injectAdStyles();
	slot.append(renderAd(ad, { onClick: (ad) => reporter.report(ad, 'click') }));
	reporter.report(ad, 'view');
}
```

The look comes from the advert's `style`. Override it with the CSS variables `--litfass-bg`,
`--litfass-fg` and `--litfass-accent`, or with the `.litfass-ad`, `.litfass-ad--card|banner|poster` and
`.litfass-ad__*` classes. Apps with their own markup can use `adStyleVars(ad.style)`. `pickAd` returns a
copy with the day's A/B creative resolved and gives boosted adverts triple weight; `localize` and the
renderers resolve an `ab` variant too. For rewarded slots,
`rewardedCountdown(seconds, { onTick, onDone })` runs the timer, and your app grants the reward and
reports `reward`. `openAdLink` opens `t.me` links inside Telegram when running as a Mini App.

Loading the feed from the browser sends the visitor's IP address to the feed server for that request.
Nothing is logged, but if you want to avoid even that, fetch the feed (and send events) from your own backend.

## Telegram bots

```sh
pip install "litfass[telegram] @ https://github.com/militaernews/litfass/releases/download/v0.3.2/litfass-0.3.2.tar.gz"   # no git needed
```

```python
from litfass import FrequencyCap, fetch_feed, pick_ad, report_events, send_ad

CAP = FrequencyCap(max_views=1, window=6 * 3600)  # one advert per chat every six hours

async def maybe_advertise(bot, chat_id: int, lang: str | None):
    ads = await fetch_feed(FEED_URL)
    ad = pick_ad(ads, "chat")
    if ad and CAP.record(chat_id):
        await send_ad(bot, chat_id, ad, lang)
        await report_events(FEED_URL, [(ad.id, "view")])
```

## Running the server

```sh
cd litfass/server
pip install -r requirements.txt
LITFASS_TOKEN=… LITFASS_ADMIN_IDS=123,456 LITFASS_PUBLIC_URL=https://ads.example.org python -m litfass_server
python -m litfass_server.profile   # once: name, descriptions and the logo as profile photo
```

`LITFASS_DB` (default `data/litfass.db`), `LITFASS_PORT` (default 3792), `LITFASS_STATS_TOKEN` (unlocks
`/v1/admin/stats`), `LITFASS_SITE_TOKEN` (lets the site act for its signed-in users, see below) and
`LITFASS_CHANNEL_ID` (destination channel for `/add_advertisement`, falling back to `CHANNEL_MAIN`;
unset disables that flow) are optional.

In production the bot and feed server run as one long-lived container on a server, started from a
checkout of this repository with `litfass/server` as the working directory. The SQLite database in
`server/data/` and the `.env` file stay on the server and are never committed.

## Manager on the site

The MilitärNews site (`frontend/` in the militaernews/mn-sv repository) has the manager at `/litfass`: adverts (create,
edit, boost, delete; video post links, A/B English creative, join tasks), placements (free adverts, price per click
1–1000 Stars with 1 as default, boost only) and statistics. Boosts cost 20 Stars for 7 days.

- **Sign-in.** The page uses the site's own login. Signed-out visitors see a short intro and a sign-in
  link. Adverts, placements and Stars are tied to the account id: Telegram accounts use their Telegram
  user id, other accounts a stable negative id derived by the site.
- **Server to server.** The browser talks to the site's `POST /api/litfass`. The site forwards each
  action to `POST /litfass/v1/admin/ui` on the feed server with the shared secret
  `x-litfass-site-token` and the viewer's Telegram id in `x-litfass-uid` (plus `x-litfass-username` and
  a percent-encoded `x-litfass-name`). The server accepts these only when the secret matches its
  `LITFASS_SITE_TOKEN`; the Mini App's signed `x-telegram-init-data` keeps working as before.
  Admins (`LITFASS_ADMIN_IDS`) see and change everything, everyone else only their own adverts and
  placements.
- **Public feeds.** `/litfass/v1/...` on the site passes feeds, events, media and stats through to the
  feed server unchanged and unauthenticated, so feed URLs that point at the site keep working. Set
  `LITFASS_PUBLIC_URL` on the server to `https://<your-site>/litfass`.

The site needs `LITFASS_API_ORIGIN` (the feed server's origin, never part of a feed URL or the
repository) and `LITFASS_SITE_TOKEN` (the same secret as on the server).

## Development

From this repository root:

```sh
bun test src                # web package
(cd python && python3 -m pytest -q)   # Python package
(cd server && python3 -m pytest -q)   # bot and feed server
bun install && bun run build  # dist/ is committed so git installs need no build step
```

CI and release workflows test the web, Python package and server, and validate the example feed
against the schema.

MIT licensed.
