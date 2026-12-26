"""The live's chat: read from the three platforms, and its explosions found."""

import random
import time

import pytest

from src.ai import LiveMoment, LiveMoments
from src.config import Config, set_config_override
from src.live.chat import (
    ChatMessage, ChatReader, ChatUnavailable, chat_target, parse_kick_messages, parse_twitch_line,
    parse_youtube_actions, parse_youtube_page,
)
from src.live.chat_pulse import CLIP, LAUGH, ChatPulse, words_of
from src.live.session import LiveOptions, LiveSession, Piece, build_live_prompt


@pytest.fixture
def config(tmp_path):
    cfg = Config()
    cfg.temp_dir = str(tmp_path / "temp")
    set_config_override(cfg)
    yield cfg
    set_config_override(None)


def steady_chat(per_10s, seconds=300, people=200, seed=1):
    rng = random.Random(seed)
    pulse = ChatPulse()
    lines = ["boa noite", "que jogo é esse", "salve", "joga muito", "qual sua sens", "to chegando agora"]
    for _ in range(int(per_10s * seconds / 10)):
        pulse.add(rng.uniform(0, seconds), rng.randrange(people), rng.choice(lines))
    return pulse


@pytest.mark.parametrize("pace,crowd", [(0.5, 9), (5, 25), (80, 260)])
def test_laughter_far_above_the_chats_own_pace_is_a_spike(pace, crowd):
    pulse = steady_chat(pace, people=5000)
    assert pulse.spikes() == []  # normal chat is no news, small channel or huge one
    for i in range(crowd):
        pulse.add(250 + i * 8 / crowd, 10_000 + i, "KKKKKKK" if i % 4 else "meu deus")
    [spike] = pulse.spikes()
    assert 240 <= spike.start <= 252 and 250 <= spike.peak <= 262
    assert spike.laughing > 0.4 and spike.reaction == "muita risada"
    assert "laughing" in spike.describe()


def test_everybody_writing_the_same_word_is_a_spike():
    pulse = steady_chat(12)
    for i in range(12):
        pulse.add(200 + i * 0.5, 10_000 + i, random.Random(i).choice(["caiu", "CAIUUUU", "ele caiu", "caiu mano"]))
    [spike] = pulse.spikes()
    assert spike.word == "caiu" and spike.reaction == "repetindo “caiu”"


def test_one_person_flooding_the_chat_is_not_a_spike():
    pulse = steady_chat(3)
    for i in range(200):
        pulse.add(200 + i * 0.05, 99, "KKKKKKKKK")
    assert pulse.spikes() == []


def test_a_chat_just_opened_has_no_normal_to_compare_with():
    pulse = ChatPulse()
    for i in range(40):
        pulse.add(10 + i * 0.2, i, "kkkkk")
    assert pulse.spikes() == []


def test_words_and_reactions():
    assert words_of("Ele CAIUUUU de novo kkkkk") == {"caiu", "novo"}
    for text in ("kkkk", "hahaha", "rsrs", "KEKW", "😂😂", "lol"):
        assert LAUGH.search(text), text
    for text in ("haja paciência", "boa noite", "já já volto", "quero"):
        assert not LAUGH.search(text), text
    assert CLIP.search("clipa isso") and CLIP.search("corta isso") and not CLIP.search("cortar cabelo")


def test_platform_messages_are_parsed():
    assert parse_twitch_line(":ana!ana@ana.tmi.twitch.tv PRIVMSG #canal :kkkk: caiu") == ("ana", "kkkk: caiu")
    assert parse_twitch_line(":tmi.twitch.tv 001 justinfan1 :Welcome, GLHF!") is None
    kick = parse_kick_messages({"data": {"messages": [
        {"id": "a", "created_at": "2026-12-26T00:55:56Z", "content": "[emote:37226:KEKW] boa", "sender": {"username": "leo"}},
        {"id": "b", "created_at": None, "content": "x"},
    ]}})
    assert [(m[0], m[2], m[3].split()) for m in kick] == [("a", "leo", ["KEKW", "boa"])]
    youtube = parse_youtube_actions([
        {"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
            "id": "y", "timestampUsec": "1700000000000000", "authorName": {"simpleText": "@bia"},
            "message": {"runs": [{"text": "caiu "}, {"emoji": {"emojiId": "😂"}},
                                 {"emoji": {"emojiId": "UC1/x", "isCustomEmoji": True, "shortcuts": [":riso:"]}}]},
        }}}},
        {"addChatItemAction": {"item": {"liveChatViewerEngagementMessageRenderer": {}}}},
    ])
    assert youtube == [("y", 1700000000.0, "@bia", "caiu 😂 riso ")]


def test_youtube_reads_the_whole_chat_not_the_top_messages():
    menu = '"reloadContinuationData":{"continuation":"%s"}'
    page = '"INNERTUBE_API_KEY":"k" "INNERTUBE_CLIENT_VERSION":"2.0" ' + menu % "top" + menu % "all"
    assert parse_youtube_page('"continuation":"x" ' + page) == ("k", "2.0", "all")
    with pytest.raises(ChatUnavailable):
        parse_youtube_page("<html>chat desativado</html>")


@pytest.mark.asyncio
async def test_pages_are_timed_without_trusting_either_clock_and_never_twice():
    reader = ChatReader("kick", "canal")
    page = [("1", 1000.0, "ana", "oi"), ("2", 1030.0, "bia", "kkkk"), ("0", 100.0, "old", "ontem"),
            ("3", 1030.0, "Nightbot", "siga"), ("4", 1030.0, "leo", "!sorteio")]
    assert reader._add_page(page) == 5 and reader._add_page(page) == 0
    first, second = reader.drain()
    assert second.at - first.at == pytest.approx(30, abs=0.1) and abs(second.at - time.time()) < 2
    assert reader.drain() == []


def test_chat_of_each_link():
    assert chat_target("https://www.twitch.tv/gaules") == ("twitch", "gaules")
    assert chat_target("https://kick.com/canal") == ("kick", "canal")
    assert chat_target("https://www.youtube.com/@canal/live", "abcdefghijk") == ("youtube", "abcdefghijk")
    assert chat_target("https://www.youtube.com/@canal/live") is None


class FakeChat:
    platform, target, connected = "twitch", "canal", True

    def __init__(self, messages):
        self.messages = messages

    def drain(self):
        messages, self.messages = self.messages, []
        return messages


@pytest.mark.asyncio
async def test_a_silent_moment_the_chat_loved_is_looked_at_right_away(config, tmp_path):
    prompts = []

    class Hooks:
        async def find_moments(self, prompt):
            prompts.append(prompt)
            return LiveMoments(moments=[
                LiveMoment(start_time="03:00", end_time="03:22", hook_title="Caiu da cadeira", score=8, reason="queda"),
            ])

    config.live_analysis_interval_seconds = 600  # only the chat can ask for this look
    session = LiveSession("chat-look", LiveOptions(), Hooks())
    session.state["clock"] = session.transcribed_until = 205.0
    session.state["looked_until"] = session.last_look_at = 120.0
    session.energy = [-40.0] * 205  # nobody raised their voice
    assert not session.look_due() and session.message().endswith("0 cortes")

    wall = 1_000_000.0
    calm = [ChatMessage(wall + t, t, "boa") for t in range(0, 195, 7)]
    burst = [ChatMessage(wall + 200 + i * 0.3, 1000 + i, "KKKKK caiu") for i in range(20)]
    session.chat = FakeChat(calm + burst)
    session.take_chat()
    assert session.chat.messages, "nothing is placed before the first piece ties the clocks"
    session.chat_offset = -wall
    session.take_chat()
    assert not session.look_due()  # the reaction is still coming in
    assert "chat explodiu aos 03:1" in session.message() and "analisando" in session.message()

    session.state["clock"] = session.transcribed_until = 225.0
    assert session.look_due()
    session.pieces = session.order = [Piece(tmp_path / "p.ts", None, 0.0, 230.0, "r")]
    import src.live.session as module
    original, module.join_pieces = module.join_pieces, lambda pieces, output: True
    try:
        session.start_look()
        await session.look_task
    finally:
        module.join_pieces = original
    assert "CHAT REACTIONS" in prompts[0] and "laughing" in prompts[0] and '"caiu"' in prompts[0]
    _, segment, _ = session.renders.get_nowait()
    assert "Chat" in segment["reasoning"] and "muita risada" in segment["reasoning"]
    session.state["clock"] = session.transcribed_until = 270.0
    assert not session.look_due()  # one look per explosion
    assert "chat explodiu" in session.message() and "analisando" not in session.message()


def test_without_a_chat_the_prompt_says_nothing_about_it():
    assert "CHAT" not in build_live_prompt("Live", "oi", 60, 0, [])
