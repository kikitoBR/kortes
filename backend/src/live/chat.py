"""The live's public chat, read without any login while it streams.

  Twitch   anonymous IRC (TLS on port 443), message by message
  Kick     the site's public chat history, asked every couple of seconds; it
           gives 25 messages at a time, so a very fast chat is only sampled
  YouTube  the pop-out chat's own requests, at the pace YouTube asks for

Only the arrival time, an anonymous author key and the text stay, in memory, for
a few minutes. A chat that is closed, unreachable or changed never affects the
recording: the reader keeps trying quietly and the live is clipped by its voice.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import ssl
import time
from collections import deque
from datetime import datetime
from typing import Any, Deque, Dict, List, NamedTuple, Optional, Tuple

import certifi
import httpx

from ..config import get_config

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
}
TWITCH_HOST, TWITCH_PORT = "irc.chat.twitch.tv", 443
TWITCH_SILENCE_SECONDS = 420  # Twitch pings about every 5 min; more silence is a dead connection
KICK_POLL_SECONDS = 2.0
KICK_PAGE_SIZE = 25
YOUTUBE_POLL_SECONDS = (2.0, 8.0)
RETRY_SECONDS = (5, 15, 30, 60, 120)
BACKLOG_SECONDS = 600  # older messages of the first page say nothing about now
MAX_WAITING_MESSAGES = 50_000
BOTS = {
    "nightbot", "streamelements", "streamlabs", "moobot", "fossabot", "wizebot", "botrix",
    "botrixoficial", "kickbot", "soundalerts", "sery_bot", "pokemoncommunitygame", "livepix", "livepixbot",
}


class ChatMessage(NamedTuple):
    at: float  # this computer's clock
    author: int
    text: str


class ChatUnavailable(RuntimeError):
    """The live has no chat this reader can open."""


def parse_twitch_line(line: str) -> Optional[Tuple[str, str]]:
    """(author, text) of a PRIVMSG line."""
    match = re.match(r"^:([^!\s]+)![^ ]+ PRIVMSG #\S+ :(.*)$", line)
    if not match:
        return None
    text = re.sub(r"^\x01ACTION (.*)\x01$", r"\1", match.group(2))
    return match.group(1), text


def parse_kick_messages(payload: Dict[str, Any]) -> List[Tuple[str, float, str, str]]:
    """(id, sent at, author, text) of a chat history page."""
    messages = []
    for item in ((payload.get("data") or {}).get("messages") or []):
        try:
            sent = datetime.fromisoformat(str(item["created_at"]).replace("Z", "+00:00")).timestamp()
            text = re.sub(r"\[emote:\d+:([^\]]*)\]", r" \1 ", str(item.get("content") or ""))
            author = str((item.get("sender") or {}).get("username") or item.get("user_id") or "")
            messages.append((str(item["id"]), sent, author, text))
        except (KeyError, TypeError, ValueError):
            continue
    return messages


def parse_youtube_actions(actions: List[Dict[str, Any]]) -> List[Tuple[str, float, str, str]]:
    """(id, sent at, author, text) of the chat messages among the page's actions."""
    messages = []
    for action in actions or []:
        item = ((action.get("addChatItemAction") or {}).get("item") or {}).get("liveChatTextMessageRenderer")
        if not item:
            continue
        parts = []
        for run in (item.get("message") or {}).get("runs") or []:
            emoji = run.get("emoji")
            if emoji:
                shortcut = (emoji.get("shortcuts") or [""])[0].strip(":")
                parts.append(f" {shortcut} " if emoji.get("isCustomEmoji") else str(emoji.get("emojiId") or ""))
            else:
                parts.append(str(run.get("text") or ""))
        try:
            sent = int(item["timestampUsec"]) / 1_000_000
        except (KeyError, TypeError, ValueError):
            continue
        author = (item.get("authorName") or {}).get("simpleText") or item.get("authorExternalChannelId") or ""
        messages.append((str(item.get("id")), sent, str(author), "".join(parts)))
    return messages


def parse_youtube_page(html: str) -> Tuple[str, str, str]:
    """(api key, client version, continuation of the full chat) of the pop-out chat page."""
    key = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', html)
    version = re.search(r'"INNERTUBE_(?:CONTEXT_)?CLIENT_VERSION":"([^"]+)"', html) or re.search(
        r'"clientVersion":"([^"]+)"', html
    )
    first = re.search(r'"continuation":"([^"]+)"', html)
    if not key or not version or not first:
        raise ChatUnavailable("YouTube shows no chat for this live")
    # The page opens on "Top chat", which hides most messages; the menu's second
    # item is the whole chat.
    menu = re.findall(r'"reloadContinuationData":\{"continuation":"([^"]+)"', html)
    return key.group(1), version.group(1), menu[1] if len(menu) > 1 else first.group(1)


class ChatReader:
    """Follows one live's chat in the background; `drain()` hands over what arrived."""

    def __init__(self, platform: str, target: str):
        self.platform = platform
        self.target = target
        self.connected = False
        self._waiting: Deque[ChatMessage] = deque(maxlen=MAX_WAITING_MESSAGES)
        self._seen: Deque[str] = deque(maxlen=2000)
        self._seen_ids: set = set()
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self.connected = False

    def drain(self) -> List[ChatMessage]:
        messages = list(self._waiting)
        self._waiting.clear()
        return messages

    # ----- shared ------------------------------------------------------------------
    async def _run(self) -> None:
        follow = {"twitch": self._twitch, "kick": self._kick, "youtube": self._youtube}[self.platform]
        failures = 0
        while True:
            try:
                await follow()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # The first failures are worth a line; a closed chat is not news every two minutes.
                log = logger.info if failures < 3 else logger.debug
                log("Live chat (%s) not available: %s: %s", self.platform, type(exc).__name__, str(exc)[:200])
            failures = 0 if self.connected else failures + 1
            self.connected = False
            await asyncio.sleep(RETRY_SECONDS[min(failures, len(RETRY_SECONDS) - 1)])

    def _add(self, author: str, text: str, at: Optional[float] = None) -> None:
        text = text.strip()
        if not text or text.startswith("!") or author.lower().lstrip("@") in BOTS:
            return  # commands ("!sorteio") and bots are not reactions
        self._waiting.append(ChatMessage(time.time() if at is None else at, hash(author), text[:200]))

    def _add_page(self, messages: List[Tuple[str, float, str, str]]) -> int:
        """New messages of a page, timed by their distance to its newest one.

        The platform's clock and this computer's may differ by minutes; the
        distance between two messages does not.
        """
        if not messages:
            return 0
        now, newest = time.time(), max(m[1] for m in messages)
        added = 0
        for message_id, sent, author, text in sorted(messages, key=lambda m: m[1]):
            if message_id in self._seen_ids:
                continue
            if len(self._seen) == self._seen.maxlen:
                self._seen_ids.discard(self._seen[0])
            self._seen.append(message_id)
            self._seen_ids.add(message_id)
            added += 1
            if newest - sent <= BACKLOG_SECONDS:
                self._add(author, text, now - (newest - sent))
        return added

    # ----- Twitch --------------------------------------------------------------------
    async def _twitch(self) -> None:
        context = ssl.create_default_context(cafile=certifi.where())
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(TWITCH_HOST, TWITCH_PORT, ssl=context), timeout=20
        )
        try:
            nick = f"justinfan{random.randint(10_000, 999_999)}"
            writer.write(f"NICK {nick}\r\nJOIN #{self.target.lower()}\r\n".encode())
            await writer.drain()
            while True:
                raw = await asyncio.wait_for(reader.readline(), timeout=TWITCH_SILENCE_SECONDS)
                if not raw:
                    raise ConnectionError("Twitch closed the chat connection")
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if line.startswith("PING"):
                    writer.write(line.replace("PING", "PONG", 1).encode() + b"\r\n")
                    await writer.drain()
                elif " JOIN #" in line:
                    self.connected = True
                elif " RECONNECT" in line.split(" :", 1)[0]:
                    raise ConnectionError("Twitch asked to reconnect")
                else:
                    message = parse_twitch_line(line)
                    if message:
                        self._add(*message)
        finally:
            writer.close()

    # ----- Kick ------------------------------------------------------------------------
    async def _kick(self) -> None:
        async with httpx.AsyncClient(headers=HEADERS, timeout=15, follow_redirects=True) as client:
            response = await client.get(f"https://kick.com/api/v2/channels/{self.target}")
            response.raise_for_status()
            channel_id = response.json()["id"]
            errors = 0
            while True:
                try:
                    response = await client.get(f"https://web.kick.com/api/v1/chat/{channel_id}/history")
                    response.raise_for_status()
                    messages = parse_kick_messages(response.json())
                    errors = 0
                except (httpx.HTTPError, ValueError):
                    errors += 1
                    if errors >= 5:
                        raise
                    await asyncio.sleep(KICK_POLL_SECONDS * 2 ** errors)
                    continue
                self.connected = True
                new = self._add_page(messages)
                # A page made only of new messages means some were missed: ask sooner.
                await asyncio.sleep(KICK_POLL_SECONDS / 2 if new >= KICK_PAGE_SIZE else KICK_POLL_SECONDS)

    # ----- YouTube -----------------------------------------------------------------------
    async def _youtube(self) -> None:
        proxy = get_config().ytdlp_proxy
        async with httpx.AsyncClient(
            headers=HEADERS, cookies={"SOCS": "CAI"}, timeout=20, follow_redirects=True,
            proxy=proxy if proxy and proxy.startswith("http") else None,
        ) as client:
            page = await client.get(
                "https://www.youtube.com/live_chat", params={"v": self.target, "is_popout": "1"}
            )
            page.raise_for_status()
            key, version, continuation = parse_youtube_page(page.text)
            while True:
                response = await client.post(
                    "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat",
                    params={"key": key, "prettyPrint": "false"},
                    json={
                        "context": {"client": {"clientName": "WEB", "clientVersion": version}},
                        "continuation": continuation,
                    },
                )
                response.raise_for_status()
                chat = (response.json().get("continuationContents") or {}).get("liveChatContinuation")
                if not chat:
                    raise ChatUnavailable("YouTube ended the chat")
                self.connected = True
                self._add_page(parse_youtube_actions(chat.get("actions") or []))
                data = next(iter((chat.get("continuations") or [{}])[0].values()), {})
                continuation = data.get("continuation")
                if not continuation:
                    raise ChatUnavailable("YouTube ended the chat")
                asked = float(data.get("timeoutMs") or 0) / 1000
                await asyncio.sleep(min(max(asked, YOUTUBE_POLL_SECONDS[0]), YOUTUBE_POLL_SECONDS[1]))


def chat_target(url: str, video_id: Optional[str] = None) -> Optional[Tuple[str, str]]:
    """(platform, channel or video id) whose chat belongs to this live link."""
    from .capture import live_embed

    embed = live_embed(url, video_id)
    if not embed:
        return None
    return embed["platform"], embed.get("video_id") or embed["channel"]
