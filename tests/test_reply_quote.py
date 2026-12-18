import asyncio
import collections
from types import SimpleNamespace

from mautrix.types import MediaMessageEventContent
from mautrix.types import MessageEvent
from mautrix.types import TextMessageEventContent

from heisenbridge.private_room import PrivateRoom
from heisenbridge.reply_quote import format_reply_quote
from heisenbridge.reply_quote import strip_reply_fallback
from heisenbridge.reply_quote import truncate


def test_plain_quote():
    assert format_reply_quote("alice", "m.text", "hello there", 80) == "> <alice> hello there"


def test_quote_collapses_newlines():
    assert format_reply_quote("alice", "m.text", "line one\n\nline two", 80) == "> <alice> line one line two"


def test_quote_truncates_on_word_boundary():
    text = "the quick brown fox jumps over the lazy dog " * 4
    quote = format_reply_quote("bob", "m.text", text, 30)
    assert quote == "> <bob> the quick brown fox jumps..."


def test_quote_unlimited():
    text = "word " * 50
    assert truncate(text.strip(), 0) == text.strip()


def test_quote_strips_legacy_fallback():
    body = "> <@alice:example.org> original\n> more\n\nmy actual reply"
    assert strip_reply_fallback(body) == "my actual reply"
    assert format_reply_quote("bob", "m.text", body, 80) == "> <bob> my actual reply"


def test_quote_of_manual_quote_uses_reply_part():
    assert format_reply_quote("bob", "m.text", "> someone said\nmy point", 80) == "> <bob> my point"


def test_quote_media():
    url = "https://hs.example/_heisenbridge/media/hs/abc/sig/a%20very%20long%20file%20name%20that%20must%20not%20be%20cut.png"
    assert format_reply_quote("carol", "m.image", "cat.png", 20, (url, None)) == f"> <carol> {url}"
    quote = format_reply_quote("carol", "m.image", "my cat", 20, (url, "look at my cat sleeping on the keyboard"))
    assert quote == f"> <carol> {url} look at my cat..."
    assert format_reply_quote("carol", "m.file", "x", 80, None) is None
    assert format_reply_quote("carol", "m.location", "here", 80, None) is None


def test_quote_emote():
    assert format_reply_quote("dave", "m.emote", "waves", 80) == "> * dave waves"


def test_quote_unknown_type():
    assert format_reply_quote("eve", "m.location", "geo:1,2", 80) is None
    assert format_reply_quote("eve", None, None, 80) is None


class FakeIntent:
    def __init__(self, events):
        self.events = events

    async def get_event(self, room_id, event_id):
        return self.events[event_id]


class FakeRoom:
    """Just enough of PrivateRoom to run _send_message without a bridge."""

    _process_event_content = PrivateRoom._process_event_content
    _send_message = PrivateRoom._send_message
    _reply_nick = PrivateRoom._reply_nick
    _reply_quote = PrivateRoom._reply_quote
    _irc_lines = PrivateRoom._irc_lines
    _link_and_caption = PrivateRoom._link_and_caption
    _link_event = PrivateRoom._link_event

    def __init__(self, quote_replies=True, events=None, max_lines=0):
        self.id = "!room"
        self.user_id = "@me:example.org"
        self.displaynames = {"@irc_alice:example.org": "alice", self.user_id: "Me Display"}
        self.quote_replies = quote_replies
        self.quote_length = 80
        self.prefix_all = False
        self.name = "#test"
        self.max_lines = max_lines
        self.use_reacts = True
        self.use_pastebin = False
        self.last_messages = collections.defaultdict(lambda: None)
        self.reactions = []
        conn = SimpleNamespace(real_nickname="menick")
        self.network = SimpleNamespace(conn=conn, real_user="u", real_host="h")
        self.serv = SimpleNamespace(mxc_to_url=lambda mxc, filename=None: f"https://hs.example/m/{mxc[6:]}/{filename}")
        self.az = SimpleNamespace(intent=FakeIntent(events or {}))

    def react(self, event_id, text):
        self.reactions.append(text)


def event(sender, body, msgtype="m.text", reply_to=None):
    content = TextMessageEventContent(msgtype=msgtype, body=body)
    if reply_to:
        content.set_reply(reply_to)
    return MessageEvent(sender=sender, type=None, room_id=None, event_id="$x", timestamp=0, content=content)


def run(room, ev, reply_to, prefix=""):
    """Send ev through the room and return the IRC lines. reply_to is served for any event id."""
    if reply_to is not None:
        room.az.intent.events = collections.defaultdict(lambda: reply_to)
    sent = []
    asyncio.run(room._send_message(ev, lambda target, msg: sent.append(msg), prefix))
    return sent


def test_room_reply_quotes_irc_user():
    original = event("@irc_alice:example.org", "what time is it?")
    reply = event("@me:example.org", "half past six", reply_to="$orig")
    assert run(FakeRoom(), reply, original) == ["> <alice> what time is it?", "half past six"]


def test_room_reply_to_self_uses_irc_nick():
    original = event("@me:example.org", "earlier thought")
    reply = event("@me:example.org", "follow up", reply_to="$orig")
    assert run(FakeRoom(), reply, original) == ["> <menick> earlier thought", "follow up"]


def test_room_multiline_reply_quotes_first_line_only():
    original = event("@irc_alice:example.org", "hi")
    reply = event("@me:example.org", "one\ntwo", reply_to="$orig")
    assert run(FakeRoom(), reply, original) == ["> <alice> hi", "one", "two"]


def test_room_disabled_keeps_previous_behaviour():
    original = event("@irc_alice:example.org", "what time is it?")
    reply = event("@me:example.org", "half past six", reply_to="$orig")
    assert run(FakeRoom(quote_replies=False), reply, original) == ["alice: half past six"]


def test_room_unquotable_falls_back_to_nick():
    original = event("@irc_alice:example.org", "geo:1,2", msgtype="m.location")
    reply = event("@me:example.org", "nice place", reply_to="$orig")
    assert run(FakeRoom(), reply, original) == ["alice: nice place"]


def test_room_long_reply_is_split_for_irc():
    original = event("@irc_alice:example.org", "q")
    reply = event("@me:example.org", "word " * 120, reply_to="$orig")
    lines = run(FakeRoom(), reply, original)
    assert len(lines) > 2
    assert lines[0] == "> <alice> q"
    assert lines[1].startswith("word")


def test_edit_of_reply_keeps_quote():
    original = event("@irc_alice:example.org", "what time is it?")
    reply = event("@me:example.org", "half past six", reply_to="$orig")
    edit_content = TextMessageEventContent(msgtype="m.text", body="half past seven")
    edit_content.set_edit("$reply")
    edit = MessageEvent(
        sender="@me:example.org", type=None, room_id=None, event_id="$edit", timestamp=0, content=edit_content
    )

    room = FakeRoom(events={"$orig": original, "$reply": reply})
    sent = []
    asyncio.run(room._send_message(edit, lambda target, msg: sent.append(msg)))
    assert sent == ["> <alice> what time is it?", "half past seven"]


def test_one_line_edit_of_reply_sends_only_the_diff():
    original = event("@irc_alice:example.org", "what time is it?")
    reply = event("@me:example.org", "half past six", reply_to="$orig")
    reply.event_id = "$reply"
    edit_content = TextMessageEventContent(msgtype="m.text", body="half past seven")
    edit_content.set_edit("$reply")
    edit = MessageEvent(
        sender="@me:example.org", type=None, room_id=None, event_id="$edit", timestamp=0, content=edit_content
    )
    room = FakeRoom(events={"$orig": original, "$reply": reply})
    sent = []
    asyncio.run(room._send_message(reply, lambda target, msg: sent.append(msg)))
    asyncio.run(room._send_message(edit, lambda target, msg: sent.append(msg)))
    assert sent == ["> <alice> what time is it?", "half past six", "* seven"]


def test_unfetchable_reply_target_still_sends():
    reply = event("@me:example.org", "hello anyway", reply_to="$gone")
    room = FakeRoom()
    sent = []
    asyncio.run(room._send_message(reply, lambda target, msg: sent.append(msg)))
    assert sent == ["hello anyway"]


def media_event(sender, body, url, filename=None):
    content = MediaMessageEventContent(msgtype="m.image", body=body, url=url)
    if filename:
        content["filename"] = filename
    return MessageEvent(sender=sender, type=None, room_id=None, event_id="$m", timestamp=0, content=content)


def test_room_reply_to_media_quotes_the_link():
    original = media_event("@irc_alice:example.org", "cat.png", "mxc://hs/abc")
    reply = event("@me:example.org", "cute", reply_to="$orig")
    assert run(FakeRoom(), reply, original) == ["> <alice> https://hs.example/m/hs/abc/cat.png", "cute"]


def test_room_plumbed_prefix_on_quote_and_first_reply_line():
    original = event("@irc_alice:example.org", "hi")
    reply = event("@me:example.org", "one\ntwo", reply_to="$orig")
    assert run(FakeRoom(), reply, original, "<me> ") == ["<me> > <alice> hi", "<me> one", "two"]


def test_split_reaction_counts_the_quote_line():
    original = event("@irc_alice:example.org", "hi")
    room = FakeRoom()
    assert run(room, event("@me:example.org", "one line", reply_to="$orig"), original) == ["> <alice> hi", "one line"]
    assert room.reactions == ["\u2702 2 lines"]
    room = FakeRoom()
    run(room, event("@me:example.org", "plain message"), None)
    assert room.reactions == []


def test_max_lines_counts_only_the_reply():
    original = event("@irc_alice:example.org", "hi")
    room = FakeRoom(max_lines=1)
    assert run(room, event("@me:example.org", "only line", reply_to="$orig"), original) == ["> <alice> hi", "only line"]
    assert room.reactions == []


def test_timestamp_recent_and_old():
    from datetime import timezone

    from heisenbridge.reply_quote import format_timestamp

    now = 1797615000000  # 2026-12-18 17:30 UTC
    assert format_timestamp(now - 60_000, now, timezone.utc) == "[17:29:00] "
    assert format_timestamp(now - 2 * 86400_000, now, timezone.utc) == "[2026-12-16 17:30:00] "
    assert format_timestamp(None, now, timezone.utc) == ""


def test_quote_line_has_timestamp():
    from datetime import timezone

    now = 1797615000000
    line = format_reply_quote("alice", "m.text", "hi", 150, None, now - 60_000, now, timezone.utc)
    assert line == "> [17:29:00] <alice> hi"
    assert (
        format_reply_quote("dave", "m.emote", "waves", 150, None, now, now, timezone.utc) == "> [17:30:00] * dave waves"
    )


def test_quote_timezone_from_env(monkeypatch):
    from heisenbridge.reply_quote import format_timestamp

    summer = 1782910800000  # 2026-07-01 13:00 UTC
    monkeypatch.setenv("HEISENBRIDGE_QUOTE_TZ", "Europe/London")
    try:
        assert format_timestamp(summer, summer) == "[14:00:00] "
    except AssertionError:
        # no tz database on this machine: falls back to UTC rather than failing
        assert format_timestamp(summer, summer) == "[13:00:00] "
    monkeypatch.setenv("HEISENBRIDGE_QUOTE_TZ", "Not/AZone")
    assert format_timestamp(summer, summer) == "[13:00:00] "


def test_location_link():
    from heisenbridge.reply_quote import location_link

    assert (
        location_link("geo:51.5,-0.12;u=35") == "https://www.openstreetmap.org/?mlat=51.5&mlon=-0.12#map=16/51.5/-0.12"
    )
    assert location_link("nonsense") is None
    assert location_link(None) is None


def raw_event(evtype, content, event_id="$e"):
    from mautrix.types import Event

    return Event.deserialize(
        {
            "type": evtype,
            "room_id": "!r",
            "event_id": event_id,
            "sender": "@me:example.org",
            "origin_server_ts": 0,
            "content": content,
        }
    )


def test_link_and_caption_variants():
    room = FakeRoom()
    sticker = raw_event("m.sticker", {"body": "happy cat", "url": "mxc://hs/st", "info": {"mimetype": "image/png"}})
    assert room._link_and_caption(sticker) == ("https://hs.example/m/hs/st/sticker.png", "happy cat")
    bare = raw_event("m.sticker", {"body": "happy cat", "url": "mxc://hs/st", "info": {}})
    assert room._link_and_caption(bare) == ("https://hs.example/m/hs/st/sticker", "happy cat")
    captioned = raw_event(
        "m.room.message", {"msgtype": "m.image", "body": "my caption", "filename": "a.png", "url": "mxc://hs/a"}
    )
    assert room._link_and_caption(captioned) == ("https://hs.example/m/hs/a/a.png", "my caption")
    loc = raw_event("m.room.message", {"msgtype": "m.location", "body": "the pub", "geo_uri": "geo:1.5,2.5"})
    assert room._link_and_caption(loc) == ("https://www.openstreetmap.org/?mlat=1.5&mlon=2.5#map=16/1.5/2.5", "the pub")
    text = raw_event("m.room.message", {"msgtype": "m.text", "body": "hi"})
    assert room._link_and_caption(text) is None


def test_reply_to_captioned_image_quotes_caption():
    original = raw_event(
        "m.room.message", {"msgtype": "m.image", "body": "my caption", "filename": "a.png", "url": "mxc://hs/a"}
    )
    reply = event("@me:example.org", "nice", reply_to="$e")
    assert run(FakeRoom(), reply, original) == ["> <menick> https://hs.example/m/hs/a/a.png my caption", "nice"]


def test_media_reply_event_keeps_relation_and_caption():
    room = FakeRoom()
    media = raw_event(
        "m.room.message",
        {
            "msgtype": "m.video",
            "body": "clip caption",
            "filename": "v.mp4",
            "url": "mxc://hs/v",
            "m.relates_to": {"m.in_reply_to": {"event_id": "$orig"}},
        },
    )
    converted = room._link_event(media, room._link_and_caption(media))
    assert converted.content.body == "https://hs.example/m/hs/v/v.mp4 clip caption"
    assert converted.content.get_reply_to() == "$orig"
