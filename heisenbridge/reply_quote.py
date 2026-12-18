"""
Helpers for bridging Matrix replies to IRC the way IRC users quote by hand:
the original goes first as a quoted chat log line, the reply follows on its
own line.

    > [17:35:02] <alice> what time is it?
    half past six

The timestamp makes the quote read as a log line rather than a second "<nick>"
message. Times use HEISENBRIDGE_QUOTE_TZ (an IANA zone name, default UTC).

IRC has no reply metadata, so the quote is the only context the other side gets.
"""
import os
import re
import time
from datetime import datetime
from datetime import timezone
from typing import Optional
from typing import Tuple

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

DEFAULT_QUOTE_LENGTH = 150

MEDIA_TYPES = ("m.image", "m.video", "m.audio", "m.file")


def location_link(geo_uri: Optional[str]) -> Optional[str]:
    """geo:51.5,-0.12;u=35 -> an OpenStreetMap link IRC users can open."""
    m = re.match(r"^geo:(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)", geo_uri or "")
    if not m:
        return None
    lat, lon = m.group(1), m.group(2)
    return f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=16/{lat}/{lon}"


def collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def strip_reply_fallback(body: str) -> str:
    # legacy clients prepend "> <@user:server> original\n\n" to replies
    if (body.startswith("> <") or body.startswith("> * <")) and "\n" in body:
        lines = body.split("\n")
        while lines and lines[0].startswith(">"):
            lines.pop(0)
        return "\n".join(lines).strip()
    return body


def strip_leading_quotes(body: str) -> str:
    # quoting a message that itself started with a quote should quote the reply part
    lines = body.split("\n")
    rest = [line for line in lines if line.strip()]
    while rest and rest[0].startswith(">"):
        rest.pop(0)
    return "\n".join(rest) if rest else body


def quote_timezone():
    name = os.environ.get("HEISENBRIDGE_QUOTE_TZ", "UTC")
    if ZoneInfo is None or name == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


def format_timestamp(ts_ms: Optional[int], now_ms: Optional[int] = None, tz=None) -> str:
    """[HH:MM:SS] for messages from the last day, [YYYY-MM-DD HH:MM:SS] for older ones, "" if unknown."""
    if not ts_ms:
        return ""
    tz = tz or quote_timezone()
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    when = datetime.fromtimestamp(ts_ms / 1000, tz)
    if now_ms - ts_ms > 24 * 3600 * 1000:
        return when.strftime("[%Y-%m-%d %H:%M:%S] ")
    return when.strftime("[%H:%M:%S] ")


def truncate(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,.;:") + "..."


def format_reply_quote(
    nick: str,
    msgtype: Optional[str],
    body: Optional[str],
    limit: int,
    link: Optional[Tuple[str, Optional[str]]] = None,
    timestamp: Optional[int] = None,
    now: Optional[int] = None,
    tz=None,
) -> Optional[str]:
    """
    Return the "> [HH:MM:SS] <nick> text" line to send before a reply, or None if nothing is quotable.

    For media, stickers and locations, link is the (url, caption) IRC was sent for the original;
    the url is never truncated, the caption is.
    """
    msgtype = str(msgtype) if msgtype else ""
    stamp = format_timestamp(timestamp, now, tz)

    if link:
        url, caption = link
        caption = collapse(caption or "")
        return f"> {stamp}<{nick}> {url}" + (f" {truncate(caption, limit)}" if caption else "")

    if msgtype in MEDIA_TYPES or msgtype == "m.location":
        return None

    if msgtype not in ("m.text", "m.notice", "m.emote") or not body:
        return None

    text = collapse(strip_leading_quotes(strip_reply_fallback(body)))
    if not text:
        return None

    text = truncate(text, limit)

    if msgtype == "m.emote":
        return f"> {stamp}* {nick} {text}"

    return f"> {stamp}<{nick}> {text}"
