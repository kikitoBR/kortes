"""Authenticated draft, preview and background export endpoints."""

from pathlib import Path
import logging
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from ...media_storage import MediaStorage, STORAGE_ERRORS, is_s3, media_work
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from ...database import get_db
from ...editor_document import (
    EditDocument,
    RevisionConflict,
    atomic_json,
    editor_dir,
    editor_lock,
    save_document,
    read_json,
)
from ...config import get_config
from ...desktop import EDITED_MARK, clip_file_name
from ...emoji_captions import POWER_WORDS
from ...editor_look import caption_looks, font_facts
from ...font_registry import get_available_fonts
from ...services.editor_service import prefetch_next_clip, read_state
from ...services.task_service import TaskService
from ...workers.job_queue import JobQueue
from ...utils.async_helpers import run_in_thread
from .tasks import _require_task_owner, _read_json_object

router = APIRouter(prefix="/tasks", tags=["editor"])


async def context(request, db, task_id, clip_id):
    service = TaskService(db)
    await _require_task_owner(request, service, db, task_id)
    clip = await service.clip_repo.get_clip_by_id(db, clip_id)
    if not clip or clip["task_id"] != task_id:
        raise HTTPException(404, "Clipe não encontrado")
    directory = editor_dir(service.config.temp_dir, task_id, clip_id, clip["filename"])
    await db.close()
    await run_in_thread(MediaStorage().restore_editor, directory, s3_backed=is_s3(clip["file_path"]))
    return clip, directory


def job_path(directory: Path, job_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(404, "Exportação não encontrada")
    path = directory / f"job-{job_id}.json"
    if not path.exists():
        raise HTTPException(404, "Exportação não encontrada")
    return path


@router.get("/{task_id}/clips/{clip_id}/editor")
async def get_editor(
    task_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    clip, directory = await context(request, db, task_id, clip_id)
    state = await run_in_thread(read_state, directory)
    state["basis"] = clip["filename"]
    if state["status"] == "ready":
        # How each caption look and font is drawn, so the page shows what the export makes.
        documents = (state["draft"]["document"], state["original"])
        state["captionLooks"] = caption_looks()
        state["powerWords"] = sorted(POWER_WORDS)
        state["fonts"] = await run_in_thread(font_facts, [
            "TikTokSans-Regular", "Poppins-ExtraBold", "THEBOLDFONT",
            *(font["name"] for font in get_available_fonts(None)), *(d["captions"]["font"] for d in documents),
        ])
    state["jobs"] = [
        {"id": p.stem[4:], **read_json(p)}
        for p in sorted(
            directory.glob("job-*.json"), key=lambda p: p.stat().st_mtime, reverse=True
        )[:20]
    ]
    return state


@router.post("/{task_id}/clips/{clip_id}/editor/prepare", status_code=202)
async def prepare(
    task_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    clip, directory = await context(request, db, task_id, clip_id)
    prefetch = get_config().editor_prefetch_clips
    with editor_lock(directory):
        status = read_state(directory)["status"]
        if status not in {"ready", "preparing"}:
            atomic_json(directory / "asset.json", {"status": "preparing"})
    if status == "ready":
        # The user moved to this clip: get the next ones ready meanwhile.
        try:
            await prefetch_next_clip(task_id, clip_id, prefetch)
        except Exception:
            logging.getLogger(__name__).warning("Editor prefetch failed", exc_info=True)
    if status in {"ready", "preparing"}:
        return {"status": status}
    try:
        await JobQueue.enqueue_job(
            "prepare_editor", task_id, clip_id, clip["filename"], prefetch=prefetch
        )
    except Exception:
        atomic_json(
            directory / "asset.json",
            {
                "status": "failed",
                "error": "O Kortes ainda está se preparando. Tente de novo em instantes.",
            },
        )
        raise HTTPException(
            503, "O Kortes ainda está se preparando. Tente de novo em instantes."
        )
    return {"status": "preparing"}


@router.patch("/{task_id}/clips/{clip_id}/editor")
async def save(
    task_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    service = TaskService(db)
    await _require_task_owner(request, service, db, task_id)
    payload = await _read_json_object(request)
    # Restore missing files before checking the local draft revision.
    clip, directory = await context(request, db, task_id, clip_id)
    try:
        # Drafts have their own file lock and revision check. They do not
        # mutate task/clip rows, so renders must not block autosave.
        clip = await service.clip_repo.get_clip_by_id(db, clip_id)
        if not clip or clip["task_id"] != task_id:
            raise HTTPException(404, "Clipe não encontrado")
        if payload.get("basis") != clip["filename"]:
            raise HTTPException(
                409, "O clipe original mudou. Abra o editor de novo."
            )
        directory = editor_dir(
            service.config.temp_dir, task_id, clip_id, clip["filename"]
        )
        state = read_state(directory)
        if state["status"] != "ready":
            raise HTTPException(
                409, "O corte ainda está sendo preparado. Espere um instante."
            )
        revision = payload.get("revision")
        if (
            isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 0
        ):
            raise ValueError("Revisão do rascunho inválida")
        document = EditDocument.model_validate(payload.get("document"))
        result = await run_in_thread(
            save_document, directory, document, revision, state["duration"]
        )
        try:
            await run_in_thread(MediaStorage().save_editor, directory, metadata_only=True, blocking=False)
        except STORAGE_ERRORS:
            logging.getLogger(__name__).warning("Draft saved locally; S3 snapshot will retry")
        return result
    except RevisionConflict as exc:
        raise HTTPException(409, str(exc))
    except (ValueError, ValidationError) as exc:
        raise HTTPException(400, str(exc))


@router.get("/{task_id}/clips/{clip_id}/editor/media/{asset}")
async def media(
    task_id: str,
    clip_id: str,
    asset: str,
    request: Request,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    _, directory = await context(request, db, task_id, clip_id)
    if asset not in {"clean.mp4", "thumbnails.jpg"}:
        raise HTTPException(404, "A prévia ainda não está pronta")
    storage = MediaStorage()
    try:
        if (storage.enabled or (directory / ".s3-manifest").exists()) and await run_in_thread(storage.exists, storage.editor_reference(directory, asset)):
            url = await run_in_thread(storage.signed_url, storage.editor_reference(directory, asset), asset)
            return RedirectResponse(url, status_code=307, headers={"Cache-Control": "private, no-store"})
    except STORAGE_ERRORS:
        if not (directory / asset).exists():
            raise HTTPException(503, "O arquivo está indisponível agora. Tente de novo em instantes.") from None
    if not (directory / asset).exists():
        raise HTTPException(404, "A prévia ainda não está pronta")
    return FileResponse(
        directory / asset,
        media_type="video/mp4" if asset.endswith("mp4") else "image/jpeg",
        headers={"Cache-Control": "private, no-cache"},
    )


@router.post("/{task_id}/clips/{clip_id}/editor/exports", status_code=202)
async def start_export(
    task_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    clip, directory = await context(request, db, task_id, clip_id)
    payload = await _read_json_object(request)
    state = read_state(directory)
    if state["status"] != "ready":
        raise HTTPException(409, "O corte ainda está sendo preparado. Espere um instante e exporte.")
    if payload.get("basis") != clip["filename"]:
        raise HTTPException(409, "O clipe original mudou. Abra o editor de novo.")
    preset = payload.get("preset", "tiktok")
    if preset not in {"tiktok", "reels", "shorts"}:
        raise HTTPException(400, "Formato de exportação desconhecido")
    try:
        document = EditDocument.model_validate(
            payload.get("document")
        ).validate_duration(state["duration"])
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    with editor_lock(directory):
        active = [
            p
            for p in directory.glob("job-*.json")
            if read_json(p).get("status") in {"queued", "rendering"}
        ]
        if len(active) >= 3:
            raise HTTPException(429, "Este corte já tem três exportações em andamento. Espere uma terminar.")
        job_id = uuid.uuid4().hex
        atomic_json(
            directory / f"request-{job_id}.json",
            {"document": document.model_dump(), "preset": preset},
        )
        atomic_json(
            directory / f"job-{job_id}.json", {"status": "queued", "progress": 0}
        )
    try:
        await JobQueue.enqueue_job(
            "export_editor", task_id, clip_id, clip["filename"], job_id
        )
    except Exception:
        atomic_json(
            directory / f"job-{job_id}.json",
            {
                "status": "failed",
                "progress": 0,
                "error": "Não foi possível começar a exportação.",
            },
        )
        raise HTTPException(
            503, "Não foi possível começar a exportação. Sua edição está salva; tente de novo."
        )
    return {"id": job_id, "status": "queued", "progress": 0}


@router.get("/{task_id}/clips/{clip_id}/editor/exports/{job_id}")
async def export_status(
    task_id: str,
    clip_id: str,
    job_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    _, directory = await context(request, db, task_id, clip_id)
    return {"id": job_id, **read_json(job_path(directory, job_id))}


@router.delete("/{task_id}/clips/{clip_id}/editor/exports/{job_id}")
async def cancel_export(
    task_id: str,
    clip_id: str,
    job_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    _, directory = await context(request, db, task_id, clip_id)
    status = read_json(job_path(directory, job_id))
    if status["status"] in {"queued", "rendering"}:
        (directory / f"cancel-{job_id}").touch()
        if status["status"] == "queued":
            atomic_json(
                directory / f"job-{job_id}.json", {"status": "cancelled", "progress": 0}
            )
            return {"status": "cancelled"}
    return {
        "status": "cancelling" if status["status"] == "rendering" else status["status"]
    }


@router.get("/{task_id}/clips/{clip_id}/editor/exports/{job_id}/file")
async def export_file(
    task_id: str,
    clip_id: str,
    job_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    clip, directory = await context(request, db, task_id, clip_id)
    status = read_json(job_path(directory, job_id))
    output = directory / f"export-{job_id}.mp4"
    if status["status"] != "completed":
        raise HTTPException(409, "A exportação ainda não terminou")
    storage = MediaStorage()
    reference = storage.editor_reference(directory, output.name)
    try:
        if (storage.enabled or (directory / ".s3-manifest").exists()) and await run_in_thread(storage.exists, reference):
            url = await run_in_thread(storage.signed_url, reference, clip_file_name(clip, EDITED_MARK), attachment=True)
            return RedirectResponse(url, status_code=307, headers={"Cache-Control": "private, no-store"})
    except STORAGE_ERRORS:
        if not output.exists():
            raise HTTPException(503, "O arquivo está indisponível agora. Tente de novo em instantes.") from None
    if not output.exists():
        raise HTTPException(409, "A exportação ainda não terminou")
    return FileResponse(
        output,
        media_type="video/mp4",
        filename=clip_file_name(clip, EDITED_MARK),
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/{task_id}/editor/combine", status_code=202)
@media_work
async def combine(task_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    service = TaskService(db)
    await _require_task_owner(request, service, db, task_id)
    payload = await _read_json_object(request)
    ids = payload.get("clip_ids")
    if (
        not isinstance(ids, list)
        or not 2 <= len(ids) <= 20
        or not all(isinstance(i, str) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise HTTPException(400, "Escolha de 2 a 20 cortes diferentes")
    entries = []
    for clip_id in ids:
        clip = await service.clip_repo.get_clip_by_id(db, clip_id)
        if not clip or clip["task_id"] != task_id:
            raise HTTPException(404, "Clipe não encontrado")
        directory = editor_dir(
            service.config.temp_dir, task_id, clip_id, clip["filename"]
        )
        await run_in_thread(MediaStorage().restore_editor, directory)
        state = read_state(directory)
        if state["status"] != "ready":
            raise HTTPException(409, "Um dos cortes ainda está sendo preparado. Espere um instante.")
        entries.append(
            {
                "id": clip_id,
                "filename": clip["filename"],
                "document": state["draft"]["document"],
                "state": {
                    k: state.get(k) for k in ("width", "height", "hasAudio", "fps", "camera", "split", "gameplay")
                },
                "ranges": await run_in_thread(service._get_clip_source_ranges, clip),
            }
        )
    await db.close()
    anchor = entries[0]
    directory = editor_dir(
        service.config.temp_dir, task_id, anchor["id"], anchor["filename"]
    )
    job_id = uuid.uuid4().hex
    with editor_lock(directory):
        active = [
            p
            for p in directory.glob("job-*.json")
            if read_json(p).get("status") in {"queued", "rendering"}
        ]
        if len(active) >= 3:
            raise HTTPException(
                429, "Espere uma exportação terminar antes de juntar os cortes"
            )
        atomic_json(directory / f"request-{job_id}.json", {"inputs": entries})
        atomic_json(
            directory / f"job-{job_id}.json", {"status": "queued", "progress": 0}
        )
    try:
        await JobQueue.enqueue_job(
            "combine_editor", task_id, anchor["id"], anchor["filename"], job_id
        )
    except Exception:
        atomic_json(
            directory / f"job-{job_id}.json",
            {
                "status": "failed",
                "progress": 0,
                "error": "Não foi possível começar a exportação.",
            },
        )
        raise HTTPException(503, "Não foi possível começar agora. Tente de novo em instantes.")
    return {"id": job_id, "anchor_clip_id": anchor["id"]}
