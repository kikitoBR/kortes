"""Kortes Desktop setup: the license and the AssemblyAI key (only in the desktop edition)."""

import asyncio
import logging
import os
import re
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ...auth_headers import resolve_authenticated_user_id
from ...config import get_config
from ...database import get_db
from ...desktop import (
    ACCOUNT_TOKEN_SETTING,
    SetupError,
    account_token,
    check_assemblyai_key,
    check_license,
    save_settings,
    site_request,
)
from ...media import cloud_transcription
from ...runtime_settings import get_cached_setting
from ...utils.async_helpers import run_in_thread

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/desktop", tags=["desktop"])


class KeyPayload(BaseModel):
    key: str


class AccountPayload(BaseModel):
    email: str
    password: str
    name: str = ""


class SupportPayload(BaseModel):
    category: str = "support"
    message: str
    contact: str = ""


class SupportReply(BaseModel):
    message: str


def _error(exc: SetupError) -> JSONResponse:
    return JSONResponse({"detail": exc.message, "code": exc.code}, status_code=exc.status)


def _license_payload(info) -> dict:
    return {
        "name": info.name,
        "status": info.status,
        "expires_at": info.expires_at,
        "devices": info.devices,
        "max_devices": info.max_devices,
    }


@router.get("/setup")
async def get_setup(request: Request, db: AsyncSession = Depends(get_db)):
    """What is configured. The license is checked live, so the page shows its real state."""
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    assemblyai_configured = bool(config.assembly_ai_api_key)
    # Three questions to the internet, asked together: one after the other they took over 3 s.
    license_state, account, included = await asyncio.gather(
        _license_state(config),
        _account_state(db),
        run_in_thread(cloud_transcription.available, config),
    )
    return {
        "account": account,
        "license": license_state,
        "assemblyai": {"configured": assemblyai_configured},
        "transcription": "assemblyai" if assemblyai_configured else "whisper",
        # Included transcription (the Kortes site); local_transcription: the customer keeps the audio on the PC.
        "included_transcription": included,
        "local_transcription": get_cached_setting(cloud_transcription.LOCAL_ONLY_SETTING) == "1",
        "whisper_fallback": config.transcription_fallback == "whisper",
        # Signed in (the license comes with the account); a license typed by hand
        # before accounts existed still works.
        "ready": bool(account.get("signed_in")) or license_state.get("info") is not None,
    }


async def _license_state(config) -> dict:
    state: dict = {"configured": bool(config.openai_api_key)}
    if config.openai_api_key:
        try:
            state["info"] = _license_payload(await check_license(config.openai_api_key, config.license_server_url))
        except SetupError as exc:
            state["error"] = {"code": exc.code, "message": exc.message}
    return state


async def _account_state(db: AsyncSession) -> dict:
    """The signed-in account, read live from the site (plan and free cuts left)."""
    token = account_token()
    if not token:
        return {"signed_in": False}
    config = get_config()
    status, body = await site_request("GET", "/account", site_url=config.kortes_site_url, license_key=token)
    if status == 200 and isinstance(body, dict):
        return {"signed_in": True, **body}
    if status in (401, 403) and isinstance(body, dict):
        # Signed out on the site (session replaced, account moved or blocked): sign out here too.
        if body.get("code") in {"signed_out", "other_device", "blocked"}:
            await save_settings(db, {ACCOUNT_TOKEN_SETTING: None, "OPENAI_API_KEY": None})
        return {"signed_in": False, "error": body.get("detail")}
    # Site unreachable: keep working with what is saved.
    return {"signed_in": True, "offline": True}


async def _account_call(path: str, payload: AccountPayload, request: Request, db: AsyncSession):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    status, body = await site_request(
        "POST", path, site_url=config.kortes_site_url, license_key=None,
        payload={"email": payload.email, "password": payload.password, "name": payload.name},
    )
    if status == 200 and isinstance(body, dict) and body.get("token") and body.get("license"):
        await save_settings(db, {ACCOUNT_TOKEN_SETTING: body["token"], "OPENAI_API_KEY": body["license"]})
        logger.info("Desktop signed in to its Kortes account")
        return {"account": {"signed_in": True, **(body.get("account") or {})}}
    return _relay(status, body)


class EmailPayload(BaseModel):
    email: str


@router.post("/account/check")
async def account_check(payload: EmailPayload, request: Request, db: AsyncSession = Depends(get_db)):
    """Sign-in starts with the e-mail: says whether to ask for the password, create one (bought, first
    access) or create a free account."""
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    status, body = await site_request(
        "POST", "/auth/check", site_url=config.kortes_site_url, license_key=None, payload={"email": payload.email},
    )
    return _relay(status, body)


@router.get("/version")
async def app_version(request: Request, db: AsyncSession = Depends(get_db)):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    return {"version": os.getenv("KORTES_APP_VERSION", "")}


@router.post("/account/login")
async def account_login(payload: AccountPayload, request: Request, db: AsyncSession = Depends(get_db)):
    return await _account_call("/auth/login", payload, request, db)


@router.post("/account/signup")
async def account_signup(payload: AccountPayload, request: Request, db: AsyncSession = Depends(get_db)):
    return await _account_call("/auth/signup", payload, request, db)


@router.post("/account/set-password")
async def account_set_password(payload: AccountPayload, request: Request, db: AsyncSession = Depends(get_db)):
    """First access of an account bought on Kirvano: its first password."""
    return await _account_call("/auth/set-password", payload, request, db)


@router.get("/account")
async def get_account(request: Request, db: AsyncSession = Depends(get_db)):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    return await _account_state(db)


@router.post("/account/logout")
async def account_logout(request: Request, db: AsyncSession = Depends(get_db)):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    token = account_token()
    if token:
        await site_request("POST", "/auth/logout", site_url=config.kortes_site_url, license_key=token)
    await save_settings(db, {ACCOUNT_TOKEN_SETTING: None, "OPENAI_API_KEY": None})
    return {"account": {"signed_in": False}}


@router.post("/license")
async def set_license(payload: KeyPayload, request: Request, db: AsyncSession = Depends(get_db)):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    key = payload.key.strip()
    try:
        info = await check_license(key, config.license_server_url)
    except SetupError as exc:
        return _error(exc)
    await save_settings(db, {"OPENAI_API_KEY": key})
    logger.info("Desktop license saved for %s", info.name)
    return {"license": _license_payload(info)}


@router.delete("/license")
async def remove_license(request: Request, db: AsyncSession = Depends(get_db)):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    await save_settings(db, {"OPENAI_API_KEY": None})
    return {"ok": True}


@router.post("/assemblyai")
async def set_assemblyai(payload: KeyPayload, request: Request, db: AsyncSession = Depends(get_db)):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    key = payload.key.strip()
    try:
        await check_assemblyai_key(key)
    except SetupError as exc:
        return _error(exc)
    await save_settings(db, {"ASSEMBLY_AI_API_KEY": key})
    return {"assemblyai": {"configured": True}}


@router.delete("/assemblyai")
async def remove_assemblyai(request: Request, db: AsyncSession = Depends(get_db)):
    """Without a key, every video is transcribed by Whisper on this computer."""
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    await save_settings(db, {"ASSEMBLY_AI_API_KEY": None})
    return {"assemblyai": {"configured": False}}


class LocalTranscriptionPayload(BaseModel):
    enabled: bool


@router.post("/local-transcription")
async def set_local_transcription(
    payload: LocalTranscriptionPayload, request: Request, db: AsyncSession = Depends(get_db)
):
    """On: the audio never leaves this computer, Whisper transcribes everything."""
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    await save_settings(db, {cloud_transcription.LOCAL_ONLY_SETTING: "1" if payload.enabled else None})
    return {"local_transcription": payload.enabled}


# Support and "Novidades": relayed to the Kortes site with this PC's license.

_announcements_cache: dict = {"until": 0.0, "items": []}
ANNOUNCEMENTS_CACHE_SECONDS = 60


@router.get("/announcements")
async def get_announcements(request: Request, db: AsyncSession = Depends(get_db)):
    """Published announcements. When the site is unreachable, the last list (or none)."""
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    now = time.monotonic()
    if _announcements_cache["until"] > now:
        return {"announcements": _announcements_cache["items"]}
    status, body = await site_request("GET", "/announcements", site_url=config.kortes_site_url, license_key=None)
    if status == 200 and isinstance(body, dict) and isinstance(body.get("announcements"), list):
        _announcements_cache.update(until=now + ANNOUNCEMENTS_CACHE_SECONDS, items=body["announcements"])
    else:
        _announcements_cache["until"] = now + 60
    return {"announcements": _announcements_cache["items"]}


def _relay(status: int, body) -> JSONResponse:
    return JSONResponse(body if isinstance(body, dict) else {"detail": "Resposta inválida do servidor do Kortes."}, status_code=status)


def _no_license() -> JSONResponse:
    return JSONResponse(
        {"detail": "Ative sua licença em Configurações para falar com o suporte.", "code": "license_missing"},
        status_code=400,
    )


@router.get("/support")
async def list_support(request: Request, db: AsyncSession = Depends(get_db)):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    if not config.openai_api_key:
        return _no_license()
    return _relay(*await site_request(
        "GET", "/support", site_url=config.kortes_site_url, license_key=config.openai_api_key
    ))


@router.post("/support")
async def create_support(payload: SupportPayload, request: Request, db: AsyncSession = Depends(get_db)):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    if not config.openai_api_key:
        return _no_license()
    return _relay(*await site_request(
        "POST", "/support", site_url=config.kortes_site_url, license_key=config.openai_api_key,
        payload=payload.model_dump(),
    ))


@router.post("/support/{thread_id}/messages")
async def reply_support(thread_id: str, payload: SupportReply, request: Request, db: AsyncSession = Depends(get_db)):
    config = get_config()
    await resolve_authenticated_user_id(request, db, config)
    if not config.openai_api_key:
        return _no_license()
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", thread_id):
        return JSONResponse({"detail": "Conversa não encontrada."}, status_code=404)
    return _relay(*await site_request(
        "POST", f"/support/{thread_id}/messages", site_url=config.kortes_site_url,
        license_key=config.openai_api_key, payload=payload.model_dump(),
    ))


# "Lives agendadas": channels watched every minute; their next live is cut by itself
# (services/live_schedule.py, cron check_live_schedules in the worker).

_OPTION_KEYS = {
    "font_options", "caption_template", "processing_mode", "output_format", "add_subtitles",
    "cut_long_pauses", "pause_threshold_ms", "remove_filler_words", "filtered_words",
    "clip_duration", "webcam_region", "hook_intro", "clip_count", "strictness",
    "title_overlay", "title_style",
}


class LiveSchedulePayload(BaseModel):
    url: str
    title: str = ""
    options: dict = {}
    hours_from: int | None = None
    hours_to: int | None = None


class LiveScheduleUpdate(BaseModel):
    active: bool | None = None
    hours_from: int | None = None
    hours_to: int | None = None
    all_day: bool = False


def _hour(value: int | None) -> int | None:
    return value if isinstance(value, int) and 0 <= value <= 23 else None


def _schedule_payload(item: dict) -> dict:
    from ...live.capture import live_platform

    def when(value):
        return value.isoformat() if value is not None else None

    return {
        "id": item["id"],
        "url": item["url"],
        "title": item.get("title") or "",
        "platform": live_platform(item["url"]),
        "active": bool(item.get("active")),
        "hours_from": item.get("hours_from"),
        "hours_to": item.get("hours_to"),
        "state": item.get("state") or "waiting",
        "last_error": item.get("last_error"),
        "last_task_id": item.get("last_task_id"),
        "task_status": item.get("task_status"),
        "last_started_at": when(item.get("last_started_at")),
        "checked_at": when(item.get("checked_at")),
        "options": {
            key: (item.get("options") or {}).get(key)
            for key in ("clip_duration", "output_format", "clip_count")
        },
    }


@router.get("/activity")
async def get_activity(db: AsyncSession = Depends(get_db)):
    """For the Kortes window (Electron): what closing the program or letting the PC sleep
    would interrupt. Only counts, and the backend listens on this PC alone: no sign-in."""
    from datetime import datetime

    from sqlalchemy import text

    from ...repositories.live_schedule_repository import LiveScheduleRepository
    from ...services.live_schedule import within_hours

    row = (
        await db.execute(
            text(
                "SELECT COUNT(*) FILTER (WHERE s.type = 'live') AS lives, "
                "COUNT(*) FILTER (WHERE s.type IS DISTINCT FROM 'live') AS videos "
                "FROM tasks t LEFT JOIN sources s ON s.id = t.source_id "
                "WHERE t.status IN ('queued', 'processing')"
            )
        )
    ).one()
    hour = datetime.now().hour
    watching = [
        item for item in await LiveScheduleRepository.active(db)
        if within_hours(item["hours_from"], item["hours_to"], hour)
    ]
    return {"lives": row.lives, "videos": row.videos, "watching": len(watching)}


@router.get("/lives")
async def list_live_schedules(request: Request, db: AsyncSession = Depends(get_db)):
    from ...repositories.live_schedule_repository import LiveScheduleRepository

    user_id = await resolve_authenticated_user_id(request, db, get_config())
    return {"schedules": [_schedule_payload(item) for item in await LiveScheduleRepository.list_for_user(db, user_id)]}


@router.post("/lives")
async def create_live_schedule(payload: LiveSchedulePayload, request: Request, db: AsyncSession = Depends(get_db)):
    from ...live.capture import live_platform, schedulable_live_url
    from ...repositories.live_schedule_repository import LiveScheduleRepository

    user_id = await resolve_authenticated_user_id(request, db, get_config())
    url = schedulable_live_url(payload.url)
    if not url:
        return JSONResponse(
            {
                "detail": "Cole o link de um canal: twitch.tv/canal, kick.com/canal ou youtube.com/@canal.",
                "code": "LIVE_SCHEDULE_URL",
            },
            status_code=422,
        )
    options = {key: value for key, value in (payload.options or {}).items() if key in _OPTION_KEYS}
    title = payload.title.strip() or url.rstrip("/").split("/")[-1 if live_platform(url) != "youtube" else -2]
    schedule_id = await LiveScheduleRepository.upsert(
        db, user_id, url, title, options, _hour(payload.hours_from), _hour(payload.hours_to)
    )
    item = await LiveScheduleRepository.get(db, schedule_id, user_id)
    return _schedule_payload(item) if item else {"id": schedule_id}


@router.patch("/lives/{schedule_id}")
async def update_live_schedule(
    schedule_id: str, payload: LiveScheduleUpdate, request: Request, db: AsyncSession = Depends(get_db)
):
    from ...repositories.live_schedule_repository import LiveScheduleRepository

    user_id = await resolve_authenticated_user_id(request, db, get_config())
    values: dict = {}
    if payload.active is not None:
        values["active"] = payload.active
    if payload.all_day:
        values["hours_from"] = values["hours_to"] = None
    elif payload.hours_from is not None or payload.hours_to is not None:
        values["hours_from"] = _hour(payload.hours_from)
        values["hours_to"] = _hour(payload.hours_to)
    if not await LiveScheduleRepository.update_settings(db, schedule_id, user_id, values):
        return JSONResponse({"detail": "Agendamento não encontrado."}, status_code=404)
    item = await LiveScheduleRepository.get(db, schedule_id, user_id)
    return _schedule_payload(item) if item else {"id": schedule_id}


@router.delete("/lives/{schedule_id}")
async def delete_live_schedule(schedule_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    from ...repositories.live_schedule_repository import LiveScheduleRepository

    user_id = await resolve_authenticated_user_id(request, db, get_config())
    if not await LiveScheduleRepository.delete(db, schedule_id, user_id):
        return JSONResponse({"detail": "Agendamento não encontrado."}, status_code=404)
    return {"ok": True}
