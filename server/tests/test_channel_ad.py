from types import SimpleNamespace

from telegram.error import TelegramError

from litfass_server.bot import (
    CHANNEL_AD,
    Ctx,
    add_advertisement_command,
    cancel,
    channel_save,
    channel_skip,
    on_channel_media,
    on_photo,
    on_text,
    send_channel_preview,
)
from litfass_server.store import Store
from litfass_server.texts import STRINGS, t

ADMIN = SimpleNamespace(id=1, language_code="en")
CHANNEL = -100123456


def test_channel_ad_strings_have_all_translations():
    assert STRINGS.missing() == {"de": []}
    assert STRINGS.unknown() == {"de": []}


class FakeSent:
    def __init__(self, bot, kind, args, kwargs):
        self.bot = bot
        self.kind = kind
        self.args = args
        self.kwargs = kwargs
        self.pinned = False

    async def pin(self):
        if self.bot.pin_error:
            raise self.bot.pin_error
        self.pinned = True
        self.bot.pinned.append(self)


class FakeBot:
    def __init__(self, errors=None, pin_error=None):
        self.errors = errors or {}
        self.pin_error = pin_error
        self.sent = []
        self.pinned = []

    async def _send(self, kind, *args, **kwargs):
        if kind in self.errors:
            raise self.errors[kind]
        sent = FakeSent(self, kind, args, kwargs)
        self.sent.append(sent)
        return sent

    async def send_message(self, *args, **kwargs):
        return await self._send("message", *args, **kwargs)

    async def send_photo(self, *args, **kwargs):
        return await self._send("photo", *args, **kwargs)

    async def send_video(self, *args, **kwargs):
        return await self._send("video", *args, **kwargs)

    async def send_animation(self, *args, **kwargs):
        return await self._send("animation", *args, **kwargs)


class FakeMessage:
    def __init__(self, text=None, html=None, photo=None, video=None, animation=None):
        self.text = text
        self.text_html_urled = html if html is not None else (text or "")
        self.photo = photo or []
        self.video = video
        self.animation = animation
        self.calls = []
        self.errors = {}

    async def _reply(self, kind, *args, **kwargs):
        if kind in self.errors:
            raise self.errors.pop(kind)
        self.calls.append((kind, args, kwargs))
        return FakeSent(None, kind, args, kwargs)

    async def reply_text(self, *args, **kwargs):
        return await self._reply("text", *args, **kwargs)

    async def reply_photo(self, *args, **kwargs):
        return await self._reply("photo", *args, **kwargs)

    async def reply_video(self, *args, **kwargs):
        return await self._reply("video", *args, **kwargs)

    async def reply_animation(self, *args, **kwargs):
        return await self._reply("animation", *args, **kwargs)


class FakeUpdate:
    def __init__(self, message, user=ADMIN):
        self.message = message
        self.effective_message = message
        self.effective_user = user
        self.callback_query = None


class FakeContext:
    def __init__(self, channel_id=CHANNEL, bot=None):
        self.user_data = {}
        self.bot = bot or FakeBot()
        self.application = SimpleNamespace(
            bot_data={"litfass": Ctx(Store(":memory:"), {ADMIN.id}, "https://ads.example", channel_id)}
        )


def make_update(text=None, **kwargs):
    return FakeUpdate(FakeMessage(text=text, **kwargs))


def button_of(markup):
    return markup.inline_keyboard[0][0]


async def test_channel_ad_requires_admin_and_channel():
    user = SimpleNamespace(id=2, language_code="en")
    context = FakeContext()
    update = FakeUpdate(FakeMessage(), user)
    await add_advertisement_command(update, context)
    assert update.effective_message.calls == [("text", (t("en", "admin_only"),), {})]
    assert CHANNEL_AD not in context.user_data

    context = FakeContext(channel_id=None)
    update = make_update()
    await add_advertisement_command(update, context)
    assert update.effective_message.calls == [("text", (t("en", "ad_channel_missing"),), {})]
    assert CHANNEL_AD not in context.user_data

    context = FakeContext()
    update = make_update()
    await add_advertisement_command(update, context)
    assert update.effective_message.calls == [("text", (t("en", "ad_start"),), {})]
    assert context.user_data[CHANNEL_AD]["step"] == "media"


async def test_channel_ad_text_only_with_button_previews_saves_and_pins():
    context = FakeContext()
    await add_advertisement_command(make_update(), context)

    skip = make_update()
    await channel_skip(skip, context)
    assert skip.effective_message.calls == [("text", (t("en", "ad_skip_media"),), {})]
    assert context.user_data[CHANNEL_AD]["step"] == "text"

    caption = "<b>Hello</b>\nhttps://example.com"
    text = make_update("Hello https://example.com", html=caption)
    await on_text(text, context)
    assert text.effective_message.calls == [("text", (t("en", "ad_ask_button"),), {})]
    state = context.user_data[CHANNEL_AD]
    assert state["text"] == caption and state["step"] == "button"

    button = make_update("Open")
    await on_text(button, context)
    assert button.effective_message.calls == [("text", (t("en", "ad_ask_url"),), {})]
    assert state["button"] == "Open" and state["step"] == "url"

    bad = make_update("http://insecure.example")
    await on_text(bad, context)
    assert bad.effective_message.calls == [("text", (t("en", "e_https_retry"),), {})]
    assert state["step"] == "url" and state["url"] is None

    url = make_update("https://example.com/open")
    await on_text(url, context)
    calls = url.effective_message.calls
    assert [call[0] for call in calls] == ["text", "text"]
    preview_text, preview_args, preview_kwargs = calls[0]
    assert preview_text == "text" and preview_args == (caption,)
    assert preview_kwargs["parse_mode"] == "HTML"
    assert preview_kwargs["link_preview_options"].is_disabled is True
    label = button_of(preview_kwargs["reply_markup"])
    assert (label.text, label.url) == ("Open", "https://example.com/open")
    assert calls[1][1] == (t("en", "ad_preview_question"),)
    assert state["step"] == "save"

    save = make_update()
    await channel_save(save, context)
    assert CHANNEL_AD not in context.user_data
    assert len(context.bot.sent) == 1
    sent = context.bot.sent[0]
    assert sent.kind == "message"
    assert sent.args[0] == CHANNEL and sent.args[1] == caption
    assert sent.kwargs["parse_mode"] == "HTML"
    assert sent.kwargs["link_preview_options"].is_disabled is True
    saved_button = button_of(sent.kwargs["reply_markup"])
    assert (saved_button.text, saved_button.url) == ("Open", "https://example.com/open")
    assert context.bot.pinned == [sent]
    assert save.effective_message.calls == [("text", (t("en", "ad_saved"),), {})]


async def test_channel_ad_photo_preview_without_button_then_save():
    context = FakeContext()
    await add_advertisement_command(make_update(), context)

    photo = make_update(photo=[SimpleNamespace(file_id="small"), SimpleNamespace(file_id="large")])
    await on_photo(photo, context)
    state = context.user_data[CHANNEL_AD]
    assert state["media"] == {"kind": "photo", "file_id": "large"}
    assert state["step"] == "text"
    assert photo.effective_message.calls == [("text", (t("en", "ad_ask_text"),), {})]

    await on_text(make_update("Text", html="<i>Text</i>"), context)
    button = make_update()
    await channel_skip(button, context)
    assert state["step"] == "save" and state["button"] is None and state["url"] is None
    assert [call[0] for call in button.effective_message.calls] == ["photo", "text"]
    photo_args, photo_kwargs = button.effective_message.calls[0][1], button.effective_message.calls[0][2]
    assert photo_args == ("large",)
    assert photo_kwargs["caption"] == "<i>Text</i>"
    assert photo_kwargs["parse_mode"] == "HTML"
    assert photo_kwargs["reply_markup"] is None

    save = make_update()
    await channel_save(save, context)
    sent = context.bot.sent[0]
    assert sent.kind == "photo"
    assert sent.args == (CHANNEL, "large")
    assert sent.kwargs["caption"] == "<i>Text</i>"
    assert sent.kwargs["parse_mode"] == "HTML"
    assert sent.kwargs["reply_markup"] is None
    assert context.bot.pinned == [sent]


async def test_channel_ad_video_and_animation_media():
    for media_attr, expected_kind in (("video", "video"), ("animation", "animation")):
        context = FakeContext()
        await add_advertisement_command(make_update(), context)
        media = make_update(**{media_attr: SimpleNamespace(file_id=f"{expected_kind}-id")})
        await on_channel_media(media, context)
        state = context.user_data[CHANNEL_AD]
        assert state["media"] == {"kind": expected_kind, "file_id": f"{expected_kind}-id"}
        assert state["step"] == "text"
        await on_text(make_update("Caption", html="<b>Caption</b>"), context)
        await channel_skip(make_update(), context)
        assert context.user_data[CHANNEL_AD]["step"] == "save"
        await channel_save(make_update(), context)
        sent = context.bot.sent[0]
        assert sent.kind == expected_kind
        assert sent.args == (CHANNEL, f"{expected_kind}-id")
        assert sent.kwargs["caption"] == "<b>Caption</b>"
        assert context.bot.pinned == [sent]


async def test_channel_ad_cancel_discards_draft():
    context = FakeContext()
    await add_advertisement_command(make_update(), context)
    update = make_update()
    await cancel(update, context)
    assert CHANNEL_AD not in context.user_data
    assert update.effective_message.calls == [("text", (t("en", "cancelled"),), {})]


async def test_channel_ad_preview_save_and_pin_errors():
    context = FakeContext()
    await add_advertisement_command(make_update(), context)
    state = context.user_data[CHANNEL_AD]
    state.update({"text": "<b>Text</b>", "step": "save", "media": None, "button": None, "url": None})
    preview_message = FakeMessage()
    preview_message.errors["text"] = TelegramError("preview failed")
    preview = FakeUpdate(preview_message)
    await send_channel_preview(preview, state, "en")
    assert [call[0] for call in preview_message.calls] == ["text", "text"]
    assert preview_message.calls[0][2] == {"parse_mode": "HTML"}
    assert "preview failed" in preview_message.calls[0][1][0]
    assert preview_message.calls[1][1] == (t("en", "ad_preview_question"),)

    context.bot = FakeBot(errors={"message": TelegramError("send failed")})
    save = make_update()
    await channel_save(save, context)
    assert CHANNEL_AD in context.user_data
    assert save.effective_message.calls == [
        ("text", (t("en", "ad_save_error", error="send failed"),), {"parse_mode": "HTML"})
    ]

    context.bot = FakeBot(pin_error=TelegramError("cannot pin"))
    save = make_update()
    await channel_save(save, context)
    assert CHANNEL_AD not in context.user_data
    assert save.effective_message.calls == [
        ("text", (t("en", "ad_saved_unpinned", error="cannot pin"),), {"parse_mode": "HTML"})
    ]
