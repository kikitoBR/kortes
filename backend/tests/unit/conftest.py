from contextlib import asynccontextmanager

import pytest
from unittest.mock import AsyncMock


@pytest.fixture
def isolated_clip_edits(monkeypatch):
    """Keep service unit tests independent of the PostgreSQL edit boundary.

    Real transaction behavior is covered in integration/test_clip_edit_atomicity.py.
    """
    @asynccontextmanager
    async def transaction(_db, _task_id, **_kwargs):
        yield

    monkeypatch.setattr(
        "src.repositories.edit_transaction.task_edit_transaction", transaction
    )

    monkeypatch.setattr(
        "src.repositories.task_repository.TaskRepository.load_source_metadata",
        AsyncMock(return_value={}),
    )


@pytest.fixture(autouse=True)
def youtube_stays_offline(monkeypatch):
    """No unit test asks YouTube anything: enough requests and it starts refusing this connection."""
    import requests
    import yt_dlp

    def refuse(*_args, **_kwargs):
        raise yt_dlp.utils.DownloadError("YouTube is offline in the unit tests")

    def refuse_http(*_args, **_kwargs):
        raise requests.exceptions.ConnectionError("offline in the unit tests")

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", refuse)
    monkeypatch.setattr(yt_dlp.YoutubeDL, "download", refuse)
    monkeypatch.setattr("src.youtube_utils.requests.get", refuse_http)
