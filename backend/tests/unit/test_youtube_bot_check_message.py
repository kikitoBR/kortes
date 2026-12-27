"""What the person reads when YouTube refuses the connection."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from src import youtube_utils
from src.api.routes import tasks


@pytest.mark.parametrize("desktop", [True, False])
def test_the_desktop_app_never_talks_about_servers_or_cookies(monkeypatch, desktop):
    config = SimpleNamespace(desktop=desktop)
    monkeypatch.setattr(youtube_utils, "get_config", lambda: config)
    monkeypatch.setattr(tasks, "get_config", lambda: config)
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value=None))
    monkeypatch.setattr(youtube_utils, "_recent_bot_checks", {})
    url = "https://www.youtube.com/watch?v=abcdefghijk"
    youtube_utils._note_bot_check("abcdefghijk", "Sign in to confirm you’re not a bot")
    with pytest.raises(HTTPException) as refused:
        asyncio.run(tasks._preflight_youtube_source(url, 3600))
    detail = refused.value.detail
    assert detail["code"] == "YOUTUBE_BOT_CHECK"
    assert ("servidor" in detail["message"], "COOKIES" in detail["message"]) == (not desktop, not desktop)
    assert ("botão Enviar" in detail["message"]) == desktop


def test_the_google_key_never_reaches_the_error(monkeypatch):
    monkeypatch.setattr(youtube_utils, "get_config", lambda: SimpleNamespace(resolve_youtube_data_api_key=lambda: "SECRET"))

    def refuse(url, params, timeout):
        response = SimpleNamespace(status_code=403)
        raise youtube_utils.requests.exceptions.HTTPError(f"403 for url: {url}?key={params['key']}", response=response)

    monkeypatch.setattr(youtube_utils.requests, "get", refuse)
    with pytest.raises(ValueError) as error:
        youtube_utils._fetch_video_info_with_youtube_data_api("https://www.youtube.com/watch?v=abcdefghijk")
    assert "SECRET" not in str(error.value) and "403" in str(error.value)


def test_a_refusal_is_not_followed_by_more_requests(monkeypatch, tmp_path):
    asked = []

    def refuse(self, *_args, **_kwargs):
        asked.append("yt-dlp")
        raise youtube_utils.yt_dlp.utils.DownloadError("Sign in to confirm you’re not a bot")

    monkeypatch.setattr(youtube_utils.yt_dlp.YoutubeDL, "extract_info", refuse)
    monkeypatch.setattr(youtube_utils.yt_dlp.YoutubeDL, "download", refuse)
    monkeypatch.setattr(youtube_utils, "_fetch_video_info_from_web", lambda url: asked.append("page"))
    monkeypatch.setattr(youtube_utils, "_recent_bot_checks", {})
    config = youtube_utils.get_config()
    monkeypatch.setattr(config, "temp_dir", str(tmp_path))
    monkeypatch.setattr(config, "resolve_youtube_data_api_key", lambda: None)
    monkeypatch.setattr(config, "youtube_metadata_provider", "yt_dlp")
    url = "https://www.youtube.com/watch?v=abcdefghijk"
    assert youtube_utils.get_youtube_video_info(url) is None
    assert asked == ["yt-dlp"]
    assert youtube_utils.youtube_blocked_by_bot_check(url)
