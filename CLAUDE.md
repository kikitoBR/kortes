# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

SupoClip is an open-source alternative to OpusClip — an AI-powered video clipping tool that transforms long-form content into viral short clips. AGPL-3.0 licensed.

## Development Commands

### Docker (recommended)

```bash
docker-compose up -d              # Start all 5 services
docker-compose up -d --build      # Rebuild after changes
docker-compose logs -f backend    # Debug backend
docker-compose logs -f worker     # Debug video processing
docker-compose down               # Stop all services
```

Services: Frontend (:3107), Backend API (:8000, docs at /docs), Worker (ARQ), Render worker (ARQ, queue `supoclip_render`), Live worker (ARQ, queue `supoclip_live`), PostgreSQL (:5432), Redis (:6379)

### Backend (local)

Uses `uv` (not pip/poetry). Requires Python 3.11+, ffmpeg, running PostgreSQL and Redis.

```bash
cd backend
uv venv .venv && source .venv/bin/activate
uv sync

# API server (uses refactored entry point)
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000

# Worker process (required for video processing)
arq src.workers.tasks.WorkerSettings

# Render worker (renders the clips when CLIP_RENDER_QUEUE=true; compose sets it)
arq src.workers.render.RenderWorkerSettings
```

### Frontend (local)

```bash
cd frontend
pnpm install
pnpm run dev          # Dev server with Turbopack
pnpm run build        # Prisma generate + Next.js build
pnpm run lint
```

### No tests

The project currently has no test files.

## Architecture

### System Overview

```
User → Frontend (Next.js 15) → Backend API (FastAPI) → Redis Queue → ARQ Worker
                                      ↓                                  ↓
                               PostgreSQL ←───────────────────────────────┘
```

Task creation returns immediately (<100ms). Video processing happens asynchronously in the worker. Frontend connects via SSE for real-time progress updates.

### Backend: Layered Architecture

The backend uses the layered application in `main.py`; `main_refactored.py` is a compatibility import:

```
api/routes/          → HTTP handlers (tasks.py, media.py)
services/            → Business logic (task_service.py, video_service.py)
repositories/        → Raw SQL via asyncpg (task_repository.py, clip_repository.py, source_repository.py)
workers/             → ARQ job queue (tasks.py, job_queue.py, progress.py)
utils/               → Thread pool helpers for blocking operations (async_helpers.py)
```

**Key patterns:**
- All DB access goes through repository classes using raw SQL (`text()` queries), not SQLAlchemy ORM
- Blocking operations (video processing, downloads, transcription) wrapped in `run_in_thread()` to avoid blocking the async event loop
- Progress tracking uses Redis pub/sub → SSE to frontend
- Task status flow: `queued → processing → completed/error/cancelled`

### Video Processing Pipeline

1. **Input** → YouTube URL (yt-dlp) or uploaded file. YouTube videos of `YOUTUBE_PARTIAL_DOWNLOAD_MIN_SECONDS`+ (default 20 min) download only their audio first (`youtube_sections.download_youtube_audio`); each clip then fetches just its own minutes (`download_youtube_section`: reads the mp4 `sidx` index and fetches header + first fragment + the part's fragments in 10 MB blocks over 6 connections, ported from SHARINGAN; asks for new links up to twice when YouTube refuses them, falls back to an exact ffmpeg cut, then to the whole video). `services/clip_source.py` (`ClipSource`) times clips from the transcript cache and takes the picture from the section (`create_optimized_clip(render_source=...)`); the editor, caption edits and text adjustments use it too.
   A live that has just ended (yt-dlp `post_live`, for hours) has no file yet, only ~1 s pieces: any length goes audio
   first, 10 pieces at a time at 9 a second (`_Pace`; asked faster, YouTube answers 401 for a couple of seconds), ~7 min
   for a 1 h live instead of over an hour, with the percentage on the page
2. **Transcription** → AssemblyAI word-level timestamps (cached as `.transcript_cache.json`, which also stores `source_duration` and `voice_energy_db` so later edits work after the media is gone; `ffprobe_duration` falls back to it)
3. **AI Analysis** → Voice energy per second (`media/voice_energy.py`, from SHARINGAN) marks transcript lines with 🔊/🔊🔊 where the volume jumps above the video's average; the marked transcript goes to the AI and the rerank sees each candidate's peak. Pydantic AI selects viral segments (15-60s each) with virality scoring. Transcripts over 15 min are analysed in 12-min windows (2-min overlap, 3 concurrent), deduplicated, then reranked together in one comparative call (`RERANK_LLM`, default `LLM`); final count scales ~1 clip per 5 min, capped by `MAX_CLIPS` (default 10; 20 in desktop), unless the user picked a number (see "Video defaults" below)
4. **Clip Generation** → MoviePy creates 9:16 clips with:
   - Face-centered cropping: MediaPipe → OpenCV DNN → Haar cascade (fallback chain)
   - Word-synced subtitles from AssemblyAI
   - Custom fonts (TTF files in `backend/fonts/`)
   - Optional transition effects (`backend/transitions/`)
   - Optional B-roll overlays (Pexels API)
   - Caption templates with animation styles
5. **Review** → `CLIP_REVIEW_ENABLED` (default on): one AI call per clip (`ai.review_clip`, rules in `clip_review.py`, from SHARINGAN) reads the transcript before/inside/after with peaks; weak hook → new teaser, missing context → start up to 15 s earlier, dead start → up to 8 s later, cut ending → up to 8 s later, weak title → new `hook_title`. It reads only the transcript, so it runs **before** the render (`TaskService._review_segment`, also in the live worker) and its fixes go into the one render; any failure keeps the chosen moment. Audio is levelled to -14 LUFS in two passes (`loudnorm_filter_for`). The final encode is libx264 `veryfast` CRF 18 (`FINAL_VIDEO_PRESET`/`FINAL_VIDEO_CRF` in `media/common.py`): measured equal to the old `medium` CRF 19 in about half the time. The intermediate cut it starts from is `ultrafast` CRF 12 (`INTERMEDIATE_PRESET`): 2.7x faster than `veryfast` CRF 16 at the same SSIM
6. **Storage** → Clips to `{TEMP_DIR}/clips/`, metadata to PostgreSQL. Each clip is saved and pushed to the page (SSE `clip_ready`) as soon as it renders; a failed clip is skipped and counted in the progress line. A rerun of the same task (worker restart, "Retomar") keeps clips already rendered for the same moments (`reusable_clip_ids` in `task_service.py`: sharing half of the shorter one, since the Revisor and edits move a clip) and every clip the person edited (`generated_clips.edited`). Ready clips are editable once nothing is running: completed, cancelled or error (`isTaskSettled`)
7. **Render queue** → with `CLIP_RENDER_QUEUE=true` (set by docker-compose) the task's job stops after the analysis and hands the moments to `services/clip_render_queue.py`: a plan in Redis (`render_plan:{task}`, with a run id) and one arq job `render_clip` per clip on queue `supoclip_render`, served by the `render-worker` service (`workers/render.py`, `RENDER_MAX_JOBS` default 1: one clip gets the whole machine). Each clip job queues the task's next clip when it starts, so a task keeps one clip waiting and users' tasks take turns clip by clip. The last clip completes the task (email, source cleanup, show end). A worker that vanishes loses nothing: arq reruns a job cancelled by shutdown, and a crashed worker's job after `RENDER_JOB_TIMEOUT_SECONDS`; a per-clip Redis claim keeps a rerun from saving the clip twice; a job from an older run ("Retomar") does nothing. Helper machines run only the render worker against the same Redis, PostgreSQL and media storage

### Live clipping (`src/live/`, `workers/live.py`)

A live link (Twitch/Kick channel, or a YouTube video with no duration yet) creates a task with source type
`live` (`_detect_live_stream` in `routes/tasks.py`, probing with yt-dlp; at most `LIVE_MAX_CONCURRENT` at once)
and enqueues `watch_live` on the `supoclip_live` queue, served by the `live-worker` compose service (same image).
`LiveSession` (`live/session.py`, adapted from SHARINGAN's live agent):
- **Record:** ffmpeg copies the stream (no re-encode; `-copyts` only for YouTube's separate video and audio, since
  Twitch's opening ad makes the timestamps jump hours; `clock_jump` guards the live clock) into `LIVE_PIECE_SECONDS` pieces under
  `TEMP_DIR/live/<task>/pieces`. Pieces are deleted once the AI has read past them (rolling buffer, hard cap
  `LIVE_BUFFER_MAX_SECONDS`); each piece's mono AAC is kept in `audio/` (~20 MB/h).
- **Listen:** each piece is transcribed (AssemblyAI/Whisper, 3 at a time) and its voice energy measured, all on one
  live clock written to `live.transcript_cache.json` next to the never-existing timing path `live.mp4`.
- **Chat:** `live/chat.py` (`ChatReader`) follows the live's public chat with no login: Twitch anonymous IRC, Kick's
  chat history polled every 2 s (25 messages a page, so a very fast chat is sampled), YouTube's pop-out chat requests
  (the full chat, not "Top chat"). Messages go on the live clock (`chat_offset`: a finished piece's end minus its file
  time) and `live/chat_pulse.py` finds the spikes: different people writing in 10 s against that chat's previous 5 min
  (crowd, laughter, or one new word many repeat). Bots and `!commands` are dropped, nothing is stored. The prompt lists
  them under "CHAT REACTIONS"; the AI still decides. No chat = the live is clipped by its voice as before.
- **Look:** every `LIVE_ANALYSIS_INTERVAL_SECONDS` of new speech, 45 s after a strong 🔊🔊 peak or 15 s after a chat spike, `ai.find_live_moments`
  reads the last 5 min; `filter_moments` keeps finished, non-overlapping moments scoring `LIVE_MIN_SCORE`+.
- **Cut:** each moment's minutes (−20 s/+10 s) are joined into `archive/clip-NNN.mkv` (`archive.json` maps them to the
  live clock) and rendered by `create_single_clip` with `LiveClipSource` (+ review), then saved to the task as it is
  ready (SSE `clip_ready`). Editor, caption edits, "Ajustar com IA" and "apply to all" use the archive, kept
  `LIVE_ARCHIVE_DAYS` (cron `purge_live_archives`). Edits wait until the live ends (the task is "processing").
- **Watch:** while it runs the task page embeds the live and its chat (`components/app/live-watch.tsx`, official
  YouTube/Twitch/Kick players; `task.live_embed` saved at creation). `GET /tasks/live/snapshot?url=` grabs the
  stream's current frame (yt-dlp + ffmpeg) so the home page's webcam picker works for lives.
- **Control:** `POST /tasks/{id}/live/stop` `{"discard_queue": bool}` sets Redis `live_stop:` (`"1"`, or `"now"` to
  drop the queued moments) and `live_stop_requested` in the source metadata, so the page shows "Parando" at once
  (`task.live_stopping`). The session stops recording on its next poll, makes no new AI looks, and finishes only the
  clip in assembly (plus the queue unless discarded). Recording also stops at the plan's YouTube duration limit. A
  restarted worker resumes (arq retries, state.json). The live worker runs blocking steps on a 32-thread executor.

### Kortes Desktop (`KORTES_EDITION=desktop`)

The same code runs as a single-user app on the customer's PC (the web stays as it is):
- **Backend** (`config.desktop`, `src/desktop.py`, `api/routes/desktop.py`): AI is `openai:kortes` on the license
  server (`KORTES_LICENSE_URL`, default `https://gemini.kikito.site/v1`, the gemini-web2api's `kl_...` licenses)
  with the license as `OPENAI_API_KEY` and this PC's hashed id in `x-kortes-device` (`KORTES_DEVICE_ID` from the
  launcher, else a random id kept in `KORTES_DATA_DIR`). `/desktop/setup|license|assemblyai` check the keys live and
  save them encrypted in `app_settings` (`prefer_admin_value`). Transcription uses the customer's AssemblyAI key and
  falls back to local Whisper when there is none or it fails (`TRANSCRIPTION_FALLBACK=whisper`, also for lives).
  No admin, account, feedback, API-key or social routers; no social crons.
- **Frontend** (`NEXT_PUBLIC_KORTES_EDITION=desktop`, build arg; `src/lib/edition.ts`): no sign-in (a fixed local
  user, created by `getServerSession`), `src/middleware.ts` sends web-only pages home and 404s their API routes,
  no analytics/attribution/feedback/announcements, `/setup` first-run page (license, then AssemblyAI or Whisper),
  the same cards in Configurações.
- **Included transcription** (`media/cloud_transcription.py` ↔ `site/src/lib/speech.ts`): with no key of the customer's,
  the app sends the audio in 5-min MP3 parts (6 s overlap, 3 at a time) to `POST /api/v1/transcribe`; the site passes
  each to one of the owner's accounts (Painel → APIs: AssemblyAI first, then Groq; keys encrypted in `speech_keys`,
  each with its account e-mail) and answers lines, or an id to poll (`GET /api/v1/transcribe/{id}`). A part no account
  takes is done by local Whisper, and the PC does not ask again for 5 min. Done parts stay in `<stem>.cloud_parts.json`.
  Limits per customer in `speech_settings` (3 h/day free, 12 h Pro). Order in the app: the customer's own AssemblyAI
  key, the site, Whisper. Two parts are joined at a word both wrote (`_same_words`), since a provider may squeeze the
  times of a part's last words; the longest pause is the fallback. The card recommends the customer's own key (the 3 steps are open) but never requires it.
  "Transcrever só neste computador" (`KORTES_LOCAL_TRANSCRIPTION`) keeps the audio on the PC.
  An AssemblyAI account gets at most its `parallel_limit` parts at once (5 free, 200+ paid); once the app has the text,
  `DELETE /api/v1/transcribe/{id}` deletes it there. Every failure goes to **Painel → Problemas** (`site/src/lib/problems.ts`,
  table `problems`, one card per cause): APIs, site errors (`errorResponse`, `instrumentation.ts`), mail, payments, the
  license server, what the app reports (`POST /api/v1/transcribe/report`) and failed videos (`cut_jobs.error`).
- **Support and "Novidades":** the floating support button (`components/desktop/desktop-support.tsx`) and the
  announcements go through `/desktop/support*` and `/desktop/announcements` (`desktop.site_request`) to the Kortes
  site (`KORTES_SITE_URL`, default `https://kortes.com.br`) with the license, device id and `KORTES_APP_VERSION`.
  A message not seen yet opens a card above the button ("Mensagem da equipe Kortes"); closing it keeps the mark on
  the button. The panel's ready-made messages are in `site/src/lib/templates.ts`, by the customer's stage.
  The site is `site/` (Next.js on Vercel, Postgres): `/api/v1/*` for the app, `/painel` (password
  `ADMIN_PASSWORD`) to answer messages and publish announcements. See `site/README.md`.
- **Accounts and plans:** the app signs in on the site, e-mail first (`/desktop/account/check` → `/api/v1/auth/check`
  says `password` / `first` (bought, no password yet: create one) / `new` (free account)), then
  `/desktop/account/login|signup|set-password|logout`, relayed to `site/` `/api/v1/auth/*`; the site hands back a session (`KORTES_ACCOUNT_TOKEN`,
  saved encrypted) and the account's `kl_` license (saved as `OPENAI_API_KEY`, rotated on every sign-in). One PC per
  account (`x-kortes-device`). Free plan: a balance of 15 cuts per PC, up to 5 per video/live (`desktop.claim_free_clip`
  in `create_task` reserves them and returns the count; `desktop.settle_task_free_cuts`, called by the workers when
  a free video/live ends, gives back what it did not make). A free video renders its highest-virality segments
  (`task_service.best_segments`); a free live cuts its first moments as they happen and stops recording once they
  are spent (`LiveOptions.max_clips`). Free cuts carry the moving translucent Kortes mark (`media/watermark.py`,
  also on regenerate, adjust and editor export; browser export is off in desktop). Free tasks carry
  `watermark`/`free_source`/`free_clips` in the source metadata. Desktop lives look every 60 s with 20 s pieces
  (web: 120/30) so a moment is cut about a minute after it ends.
  A `kl_` key typed before accounts still works with no limit. Plans come from Kirvano (`site/` `/api/kirvano`).
  Every video/live of any plan is also logged on the site (`cut_jobs`: the claim returns a `job`, kept as `cut_job` in
  the task metadata, and the settle sends the real count); Painel → Clientes shows cuts made, app version and last seen.
  A refused settle is logged by the app ("The site refused to settle task ...").
  `/setup` and Configurações show the account card (`components/desktop/desktop-account.tsx`); the home page shows
  the free cuts left. See `site/README.md`.
- **Site funnel** (`site/`, Painel → Ao vivo, `/painel/fluxo`): `app/tracking.tsx` sends each visitor's steps (random
  browser id, no IP) to `/api/pulso` → `visitors` table (`lib/flow.ts`); the later steps come from accounts, `cut_jobs`
  and Kirvano events. Origin from `?de=`/`utm_source`/referrer. Ad pixels (`META_PIXEL_ID`, `TIKTOK_PIXEL_ID`) load only
  after consent. `lib/db.ts` applies `SCHEMA` once per version (`site_schema`). See `site/README.md` "Medição".
- **Lives agendadas** (`/lives` page, desktop only): channels (Twitch/Kick channel, YouTube `@canal` → `/@canal/live`,
  `live.capture.schedulable_live_url`) saved in `live_schedules` (`/desktop/lives` CRUD, `LiveScheduleRepository`) with
  the home form's options and an optional hours window (18→2 crosses midnight). The worker's cron
  `check_live_schedules` (every minute, desktop only; `services/live_schedule.py`) probes each due channel and, when
  it is live, creates the task through `routes.tasks.create_task_for_user` (the same code as `POST /tasks/`, so free
  cuts, capacity and defaults apply). Each broadcast is cut once (`LiveStream.stream_id`; without an id a start in
  the last 6 h counts as the same live), so a live stopped by hand is not restarted. Refusals are kept in
  `last_error` and retried (no free cuts: 30 min). The home form offers "Agendar esta live" when a channel answers
  `LIVE_NOT_ON_AIR` (yt-dlp's "not currently live" is mapped to it, `capture.looks_offline`). The app shell polls the
  list and shows a toast/Windows notice when a scheduled live starts (`LiveScheduleWatcher`). "Abrir o Kortes junto
  com o Windows" (`kortesDesktop.get/setOpenAtLogin`, Electron login item with `--kortes-startup`: starts minimized).
- **Closing and reopening** (`services/desktop_recovery.py`, run by the backend at startup): the app's Redis keeps
  nothing on disk, so tasks still "processing" go back to the queue (`enqueue_task_again`, at most 3 times), a live
  finishes the moments it had already chosen (`LiveSession.requeue_unfinished`), and an interrupted "Aplicar a todos"
  is closed. A scheduled live whose task ended in error is resumed (`resume_task_by_id`) while it is still on air.
  `GET /desktop/activity` (counts, no sign-in) lets Electron keep the PC awake and warn before closing or updating.
- **Free cuts never get lost:** a settle the site did not take waits in `pending_settlements` and the worker sends it
  again every 5 min. Once the account is Pro, old free tasks render without the mark (`watermark_removable`). A new
  video needs 3 GB free on the disk; a live stops recording under 1 GB.
- **A part that stops is started again** (`services.js` `revive`: 5 times in 10 min, then it asks to reopen): it ends the
  ffmpegs left behind, the new worker frees its queue's jobs (`desktop.release_dead_jobs`), and when Redis stops the
  backend and workers start over with it, so the backend puts the unfinished videos back. The site hears of it
  (`report_restart`, code `restart`), and of every editor failure (`report_problem`, code `editor`), in Painel → Problemas.
  Test: `node --test desktop/tests/restart.test.js`.
- Logs (`log-file.js`): each part's own file, 5 MB at most plus the one before (`<name>.1.log`). In desktop the backend
  writes no log files of its own.
- Files are named after the cut ("03 - Que susto!.mp4", `desktop.clip_file_name`); what is exported in the editor also goes
  to the cuts' folder, "(editado)", beside the ready cut.
- The app's version (`KORTES_APP_VERSION`, `GET /desktop/version`) shows in Configurações and the sidebar.
- Videos up to 10 h (`MAX_VIDEO_DURATION` defaults to 36000 in desktop mode).
- **Installer** (`desktop/build/installer.nsh`, electron-builder's `customCheckAppRunning`/`customRemoveFiles` hooks):
  after the app closes, the old version's `resources` (most of the ~29k files) is renamed aside in one step and
  deleted in the background, uninstalling renames the whole folder the same way, and the page says it takes 1-3
  minutes. An update never runs the old version's uninstaller over the same folder (`kortesSkipOldUninstaller`): it
  renames the whole folder, which fails while any program holds it, after the resources were already gone (up to 1.0.27:
  "Falha ao desinstalar os arquivos do aplicativo antigo: 2" and a Kortes that no longer opened). With the resources
  themselves in use, the page asks to close programs and nothing changes. `kortesCloseApp` replaces the stock "is it running?"
  check (it gave up after two tries with "can't close Kortes", missed a single leftover process and broke on an
  apostrophe in the path): it asks once, stops the app and what it started for up to 10 s, and offers to close an app
  opened as administrator with the Windows permission. `Kortes.exe` goes away before the copy, so nobody opens it midway. Test it with a tiny `--prepackaged` app of another
  appId and this script; two installers of the same app at once: the second leaves with code 2. The app leaves the
  install folder at startup (`process.chdir`), so a browser it opens does not hold it.
- **Opening screen** (`desktop/src/splash.js`): a bar with its percentage. The long part is the backend loading its
  modules (6-16 s), so `src/desktop_boot.py` prints how many are in and `services.js` (`followBoot`) turns that into the
  percentage, against the count of the last opening (`opening.json` in the data folder). The first opening of an install
  or of a version says it may take a little longer.
  Kortes opens when `/api/desktop/version` answers, which stays on this PC: never wait there for a route that asks the
  internet something (`/desktop/setup` did, and 1.0.22 did not open for whoever had an account). Test the opening with an
  account signed in and a slow site.
- **The page's address is always the same** (`steadyPort` in `services.js`: 41837, the next ones only while it is taken).
  The browser's storage belongs to the address, port included: with a new port per opening (up to 1.0.23) everything
  kept there was forgotten: messages and news already read, Bastidores closed, caption style. A conversation the
  customer answered never counts as new. When that storage is full, the editor drops other clips' saved drafts.
- **Releases:** the code repo (kikitoBR/kortes) is private; a `v*` tag builds the installer in Actions and publishes
  it to the public **kikitoBR/kortes-releases** (secret `RELEASES_TOKEN`: fine-grained token, Contents read/write on
  that repo). electron-updater (`desktop/package.json` `build.publish`) and the site's download button
  (`/baixar`, which finds the newest installer at the click; `site/src/app/release.ts`) read from there.
- AI calls get twice their time budget (`AI_TIMEOUT_SCALE`, default 2 in desktop): the license server answers slower
  than a provider. Its refusals (`code` in the OpenAI-shaped error) are not retried: `quota_exceeded` shows a
  neutral "IA indisponível, fale com o suporte" (customers never see the quota), blocked/expired/device-limit
  licenses show the server's message (`ai._license_refusal`). The license card shows no usage.
- Desktop transcribes in Portuguese (`TRANSCRIPTION_LANGUAGE` defaults to `pt`; `auto` detects). Whisper runs one
  transcription at a time (`_whisper_lock`), without carrying text between windows, with a pt-BR punctuated prompt,
  and `drop_whisper_hallucinations` removes subtitle credits, unsure silence and looping lines.
- Whisper on the PC is faster-whisper `small`, int8 on the CPU (`WHISPER_ENGINE=faster`, set by `services.js`;
  `transcription.FastWhisper` answers like openai-whisper's model). Measured on a debate against YouTube's captions:
  19% different words vs 34% with openai-whisper `base`, at the same speed and 0.75 vs 1.2 GB. The package ships without
  PyTorch (extra `desktop`, `--prune openai-whisper`), so the web/Docker keeps openai-whisper. The model (~480 MB) is
  downloaded on the first use, with its percentage on the page (`VideoService.download_whisper`). Audio is always read
  by our ffmpeg: faster-whisper's reader breaks on newer PyAV. Whisper sometimes drops up to 30 s of clear
  speech; a hole of 5 s+ with a voice in it (VAD) is transcribed again on its own (`FastWhisper._fill_skipped`). An unsure window (music, shouting)
  gets one second try only (`temperature` 0 then 0.4): half the time on a loud gameplay video.
- openai-whisper (web) reports its progress ("Gerando a transcrição... 42%"): a tqdm bar of ours inside `whisper.transcribe`
  hands the share done to the transcribing thread's callback (`media/transcription._install_whisper_progress_bar`).
- Whisper holds the whole audio in memory (~4 GB for 2 h), so audio over 15 min is transcribed in 10-min parts
  (`_transcribe_in_parts`; a line touching the end of a part starts the next one). What is done stays in
  `<stem>.whisper_parts.json`, so a closed app or "Retomar" goes on from there. Videos of 20 min+ show
  "neste PC... 12%, faltam cerca de 25 min" and the task page suggests an AssemblyAI key.
- A failed video tells the site why (`failures.failure_report`: step, error without keys/folders/e-mails, PC memory;
  `error` in `/clips/settle` → `cut_jobs.error`), shown in Painel → Clientes. Free cuts held by a video that gave no
  answer yet (`accounts.heldClips`) do not put a customer in "Grátis acabou".
- Loading states use the animated Kortes scissors (`components/kortes-loader.tsx`, CSS `.kortes-loader` in
  `globals.css`; the Electron splash has its own copy in `desktop/src/splash.js`). "Novidades" stays in the sidebar
  even with no announcements.
- **Try it:** `docker compose -p kortes-desktop -f docker-compose.yml -f docker-compose.desktop.yml up -d --build
  postgres redis backend worker frontend` → http://localhost:3207 (own containers, ports, network and volumes).

### Frontend Architecture

- **Next.js 15** with App Router, React 19, TailwindCSS v4
- **ShadCN UI** (New York style, stone base color, Radix primitives)
- **Better Auth** with Prisma adapter for email/password auth
- **No global state library** — React hooks only (`useState`, `useEffect`, `useSession`)
- All pages use `"use client"` — SSR is minimal
- Prisma client generated to `frontend/src/generated/prisma/` (custom output path)
- Build: `prisma generate && next build` (Prisma generate runs on both build and postinstall)

**Auth flow:** Frontend calls Better Auth → session cookie → passes `user_id` header to backend API

### Database

PostgreSQL 15. Schema in `init.sql` plus the backend's migrations (`backend/src/migrations/sql`, applied by
`init_db` at API startup). The frontend never changes the schema: no `prisma db push` (it dropped every
backend table missing from `schema.prisma`). Mixed naming conventions:
- `tasks`, `sources`, `generated_clips` → snake_case
- `session`, `account`, `verification`, `users` → camelCase (Better Auth)
- UUIDs stored as VARCHAR(36)
- Auto-update triggers on `updated_at`/`updatedAt` columns

## Key Backend Files

| File | Purpose |
|------|---------|
| `src/main_refactored.py` | Compatibility import for existing deployments |
| `src/main.py` | Canonical FastAPI application factory |
| `src/api/routes/tasks.py` | Task CRUD, SSE progress, clip editing endpoints (711 lines) |
| `src/api/routes/media.py` | Fonts, transitions, uploads, templates |
| `src/services/task_service.py` | Task orchestration, clip editing logic (574 lines) |
| `src/services/video_service.py` | Video download, transcription, AI analysis, clip generation |
| `src/workers/tasks.py` | ARQ worker task definitions |
| `src/workers/job_queue.py` | Job queue management |
| `src/workers/progress.py` | Real-time progress via Redis |
| `src/ai.py` | Pydantic AI agents, system prompt, segment validation |
| `src/video_utils.py` | Video processing, cropping, subtitles (~820 lines) |
| `src/clip_editor.py` | Clip trim, split, merge, export presets |
| `src/broll.py` | Pexels API B-roll integration |
| `src/caption_templates.py` | Caption template system |
| `src/config.py` | Environment variable configuration |
| `src/social/` | Social publishing providers (YouTube, TikTok, Instagram): OAuth, upload, metrics |
| `src/services/social_service.py` | Account connections, publish/schedule, metrics refresh, AI performance context |
| `src/repositories/social_repository.py` | `social_accounts`, `social_posts`, `social_post_metrics` SQL |
| `src/api/routes/social.py` | `/social/*` routes |

## API Endpoints (routes in `api/routes/`)

**Task lifecycle:**
- `POST /start-with-progress` — Create task, enqueue to worker (returns task_id)
- `GET /tasks/` — List user tasks
- `GET /tasks/{id}` — Get task with clips
- `GET /tasks/{id}/progress` — SSE real-time progress stream
- `POST /tasks/{id}/cancel` — Cancel processing
- `POST /tasks/{id}/resume` — Resume cancelled/errored task (a live resumes only if still on air)
- `POST /tasks/{id}/live/stop` — Stop recording a live task (the last moments still become clips)
- `DELETE /tasks/{id}` — Delete task

**Clip editing:**
- `PATCH /tasks/{id}/clips/{clip_id}` — Trim clip
- `POST /tasks/{id}/clips/{clip_id}/split` — Split at timestamp
- `POST /tasks/{id}/clips/merge` — Merge selected clips
- `PATCH /tasks/{id}/clips/{clip_id}/captions` — Update captions
- `GET /tasks/{id}/clips/{clip_id}/export?preset=tiktok` — Export with platform preset

**Media:**
- `GET /fonts`, `GET /transitions`, `GET /caption-templates`, `GET /broll/status`
- `POST /upload` — Upload video file
- `GET /clips/{filename}` — Serve generated clips

**Social publishing:**
- `GET /social/providers`, `GET /social/connections` — configured platforms and connected accounts
- `POST /social/connections/{provider}/authorize` + `/callback` — OAuth handshake (session auth only)
- `POST /social/posts` — publish or schedule a clip; `GET /social/posts?task_id=` — list with metrics
- `POST /social/posts/{id}/cancel|retry|refresh-metrics`, `DELETE /social/posts/{id}`
- `GET /social/performance` — metrics by hook type / platform / clip length (also fed into the AI prompt)
- `GET /social/performance/timeseries?days=30` — daily new views from metrics snapshots (Analytics chart)
- `GET /social/media/{token}` — public token-gated clip stream for Instagram

Worker crons (`workers/tasks.py`): every minute `dispatch_scheduled_social_posts`, hourly `refresh_social_metrics`.
Post status flow: `scheduled → queued → publishing → published/failed/cancelled`.

**API keys (programmatic access):**
- `GET /api-keys/` — List the user's API keys (metadata only)
- `POST /api-keys/` — Create a key (plaintext `sk_...` returned exactly once)
- `DELETE /api-keys/{key_id}` — Revoke a key

API keys authenticate `/tasks/*`, `/fonts` and `/upload` directly via
`Authorization: Bearer sk_...` or `x-api-key`. Resolution lives in
`auth_headers.resolve_authenticated_user_id` (API key → DB lookup, else falls
back to the frontend's HMAC-signed session headers). Only the SHA-256 hash is
stored (`api_keys` table). The frontend manages keys at `/settings/api-keys`.

## Creator (affiliate) program

Creators apply at `/settings/creator-program` (public pitch page: `/affiliate`).
Admins approve/decline/revoke in the `/admin` "Creator Program" panel. Logic
lives in `frontend/src/server/affiliates.ts`; applications are the `affiliates`
table (one per user, `slug` cleared on decline).

- **Approve** creates Stripe promotion code `SLUG` on the shared coupon
  `STRIPE_CREATOR_COUPON_ID` (default `creator-20-3mo`, 20% off for 3 months) and
  grants Pro with `subscription_provider = "affiliate"` (Stripe/Apple webhooks
  never clobber it with a non-paid state).
- **Checkout** applies the coupon from a typed/remembered code (`body.code`) or the
  signup `user_acquisition.ref`. The browser remembers validated `?ref=` codes
  (`lib/creator-code.ts`).
- **Emails** go through the backend `POST /account/affiliate-email` (SES): new
  applications to every `is_admin` user, decisions to the applicant.
- **iOS:** creators' free Pro reaches the app through the billing summary
  (`subscription_provider: "affiliate"`). The audience discount on iPhone is an
  App Store offer code: custom codes on the Pro subscription's "Creator offer"
  (20% off for 3 months), added by hand in App Store Connect; admins then mark
  "App Store code added" and the creator page shows `appStoreRedeemUrl(code)`.
  The app's paywall opens Apple's redeem sheet ("Have a creator code?").

## Environment Variables

Required in `.env` (root) or `backend/.env`:

```bash
ASSEMBLY_AI_API_KEY=...              # Required: video transcription
TRANSCRIPTION_LANGUAGE=              # Optional: empty = auto-detect; e.g. es, de, en_us forces it
LLM=google-gla:gemini-3-flash-preview # Format: provider:model-name
GOOGLE_API_KEY=...                   # Or OPENAI_API_KEY / ANTHROPIC_API_KEY
OLLAMA_BASE_URL=http://localhost:11434/v1  # Optional for ollama:* models
OLLAMA_API_KEY=...                   # Optional; required for Ollama Cloud
RERANK_LLM=                          # Optional; model for the long-video candidate rerank (default: LLM)
YOUTUBE_DOWNLOAD_PROVIDER=yt_dlp     # yt_dlp | apify
YOUTUBE_PARTIAL_DOWNLOAD=true        # Long videos: audio first, then each clip's section only
YOUTUBE_PARTIAL_DOWNLOAD_MIN_SECONDS=1200
CLIP_REVIEW_ENABLED=true             # One AI review per clip, before it is rendered
EDITOR_PREFETCH_CLIPS=2              # Clips after the opened one prepared ahead for the editor (0 = off)
CLIP_RENDER_QUEUE=true               # One render job per clip on the render worker (compose default true; bare default false)
RENDER_MAX_JOBS=1                    # Clips one render worker makes at once
RENDER_JOB_TIMEOUT_SECONDS=1800      # Also how long a vanished worker's clip waits before another worker takes it
LIVE_CLIPPING_ENABLED=true           # Live links are recorded and clipped while they stream
LIVE_MAX_CONCURRENT=2                # Lives recorded at once (live-worker max_jobs)
LIVE_PIECE_SECONDS=30                # Recording piece length (desktop default 20)
LIVE_BUFFER_MAX_SECONDS=1200         # Hard cap on buffered live video
LIVE_ANALYSIS_INTERVAL_SECONDS=120   # New speech between AI looks (desktop default 60)
LIVE_MIN_SCORE=6                     # Minimum AI score (1-10) for a live moment to become a clip
LIVE_CHAT_ENABLED=true               # Follow the live's public chat; its explosions trigger an AI look
LIVE_MAX_CLIPS=100                   # Safety cap; the minimum score is what limits a live
LIVE_MAX_HEIGHT=1080                 # Recording quality cap (720 halves disk and bandwidth)
LIVE_ARCHIVE_DAYS=7                  # How long each live clip's minutes stay for edits

# Optional
PEXELS_API_KEY=...                   # B-roll stock footage
YOUTUBE_OAUTH_CLIENT_ID=...          # Social publishing: Google OAuth client (+ _SECRET)
TIKTOK_CLIENT_KEY=...                # Social publishing: TikTok app (+ TIKTOK_CLIENT_SECRET)
INSTAGRAM_APP_ID=...                 # Social publishing: Meta app with Instagram Login (+ _SECRET)
SOCIAL_PERFORMANCE_MIN_POSTS=3       # Measured posts before AI selection is personalized
SOCIAL_PUBLISHING_ACCESS=all         # Rollout gate: all | admins (admins + allowlist) | off
SOCIAL_PUBLISHING_ALLOWED_EMAILS=    # Comma-separated beta emails when access=admins
REDIS_HOST=localhost                 # Default: localhost
REDIS_PORT=6379                      # Default: 6379
QUEUED_TASK_TIMEOUT_SECONDS=180      # Fail-safe for stuck tasks
TEMP_DIR=/tmp                        # Temp file storage
DATABASE_URL=postgresql+asyncpg://...
BETTER_AUTH_SECRET=...               # Frontend auth secret
```

## Common Workflows

### Adding fonts/transitions

Drop `.ttf` files into `backend/fonts/` or `.mp4` files into `backend/transitions/`. They auto-appear via their respective `GET` endpoints.

### Social publishing & the performance loop

Users connect accounts at `/settings/social` (OAuth via `/api/social/connect/{provider}` →
`/api/social/callback/{provider}` → backend `/social/connections/{provider}/callback`).
Publishing runs in the ARQ worker (`publish_social_post`). Metrics are pulled back hourly into
`social_post_metrics` and summarized by `SocialService.build_performance_context()`, which
`TaskService.process_task` injects into `build_transcript_analysis_prompt(performance_context=...)`.
Personalized analyses skip the shared `processing_cache` analysis entry.

- **Pages:** `/settings/social` (accounts + every scheduled post) and `/analytics` (totals, daily
  views chart, top clips, breakdowns), both in the sidebar. Clips publish from the task page.
- **Rollout gate:** `SOCIAL_PUBLISHING_ACCESS`. Outside the gate every `/social/*` route returns 403
  except `GET /social/providers`, which reports `enabled: false` with all platforms unconfigured
  (so the web and iOS hide publishing) and the disconnect routes (account deletion revokes tokens).
- **iOS app:** `POST .../authorize` with `{"client": "ios"}` prefixes the OAuth state with `m.`; the
  web callback then redirects to `supoclip://social-callback?provider&code&state` and the app
  completes `/callback` with its own session (the state stays bound to the starting user).
- **Platform approvals gate real users:** TikTok only allows sandbox target users until its audit,
  Instagram only app testers until Meta review, and YouTube uploads from an unaudited project stay
  private. Provider app IDs and setup notes are in `docs/configuration.md`.

### Modifying AI clip selection

Edit `backend/src/ai.py`: `simplified_system_prompt` controls selection criteria, `TranscriptSegment` defines the output model, `get_most_relevant_parts_by_transcript()` runs analysis with validation.

### Clip choice and captions

- `ai.CONTENT_PLAYBOOKS` (per kind of video: gameplay/live, podcast, interview, react, class, talk, story; the
  cold-viewer and "so what" tests) is shared by the analysis, rerank, review and live prompts.
- The chosen clip length (`clip_duration` short/medium/long/auto, `CLIP_DURATION_PROFILES`) is the only length the
  analysis prompt names ("DURATION TARGET"); the review never trims under its minimum (`apply_review(min_seconds=)`),
  the live prompt states it and a live moment up to 30 s short starts earlier to reach it, and the no-pick fallback
  uses its `ideal_min`. "Longo" has a hard floor of 60 s (YouTube only monetizes 60 s+; profile `floor`,
  `ai.clip_min_seconds`): the AI is asked for 62 s+, and the render (`create_single_clip(min_seconds=)` →
  `timeline.extend_keep_ranges_to_min_duration`) gives back what pause cleanup, snapping or the review took, after
  the end (or before the start at the end of the source / a live's window). Clips with given ranges (edits) keep theirs.
- `_pull_start_for_context` moves a clip that opens mid-thought ("aí ele...", "então", "mas") back up to 15 s.
- Captions (`media/captions.py`): `clean_caption_words` fixes word timings, `caption_chunks` breaks lines at pauses
  (0.6 s), sentence ends and the frame width (lines never wrap), and a line stays 0.3 s at most past its last word.

### Video processing constraints

- Output: 9:16 vertical format, H.264, even pixel dimensions (`round_to_even()`)
- Subtitles positioned at 75% down the frame
- Virality scoring: `hook_score`, `engagement_score`, `value_score`, `shareability_score` (0-25 each, summed to `virality_score` 0-100)
- Each segment gets an AI-written `hook_title` (3-9 words), persisted on `generated_clips.hook_title` and burned in by
  `captions.build_hook_title_ass` in the task's title style (`media/title_styles.py`, mirrored by
  `frontend/src/lib/title-style.ts` and the live preview `components/title-style-picker.tsx`): band preset `duas_cores`
  (default) / `faixa_cor` / `faixa` / `classico` / `destaque`, position `auto` (the webcam/game line in webcam layouts,
  else top) / top / upper / middle / lower / bottom, accent colour, size, and first ~4 s or the whole clip; up to 3
  even lines (`split_title_lines`), each its own event placed with `\pos`. Saved as `titleStyle` in the video
  defaults and `title_style` in the task metadata. Covers (`media/covers.py`) take the same style plus a font
  (`COVER_FONTS`) and a picture look (`COVER_LOOKS`).
- Static talking-head crops get a slow ~5% Ken Burns punch-in (`kenburns_zoom_fragment`); tracked pans and split screens keep their own motion
- "Auto 9:16" (`vertical`) always fills the frame. A clip with shots without a face, or whose face moves between scenes, is cropped scene by scene
  (`reframing.build_fill_pieces`): on the face, else on a small steady figure, else the middle, and it only jumps on the
  exact frame of a scene cut (`exact_scene_cuts`). The whole picture over a blur is only `vertical_blur`, never mixed in.
- **Who the crop follows** (`media/talking_face.py`; `vertical`, "Auto 9:16";
  `vertical_pan`, the old "Seguir orador", is off the page and renders the same, for old videos and the API):
  in every scene with two or more faces, whoever is talking. A small trained model (LR-ASD, MIT, 3.4 MB ONNX in
  `media/models/`, run with onnxruntime) looks at each face while it hears the voice, so no speaker labels are needed
  (Groq and Whisper write none). Changing person has a price, and never happens within 1 s of a scene cut; AssemblyAI's
  labels only make that price lower between turns; hair and clothes tell who is the same person in another angle.
  The crop moves aside to show a neighbour whole only when they are there with whoever talks for most of that stretch
  (`_beside`), and never so far that it cuts whoever talks (`crop_centre`): it did both and left clips with half a face.
  Each face is followed from look to look (`people_in_scene`):
  grouping by place on the screen made two people one when a handheld camera swings. Do not go back to rules about how much a mouth moves: tuned on one studio interview (95-99%), they got 62-72% on
  street interviews. The model, with nothing tuned: 96-100% on 6 street clips and 92-97% on 4 studio ones, against the
  transcript. Costs ~7 s for a 43 s clip with two faces. When it fails:
  the labels' own framing (`speaker_framing`), then the biggest face. `SPEAKER_FRAMING=false` turns it off.
- Webcam layouts (`WEBCAM_OUTPUT_FORMATS`): `vertical_gameplay` (webcam top), `vertical_gameplay_bottom` (game top),
  `vertical_cam_float` (game full screen, webcam 480 px wide floating at 40,300 with a white border). `vertical_blur`
  puts the whole picture over a blurred fill. The editor mirrors them (`Framing.layout` `gameplay`/`float`,
  `camPosition`, `background: "blur"`).
- `vertical_gameplay` stacks the streamer's webcam (1080x768) over a centre cut of the game (1080x1152). The webcam comes from the user's box (`webcam_region`, 0-1 fractions) or `media/webcam_detection.py` (steady face across ~24 frames, then borders at the first strong jump in per-pixel motion walking out from the face, from the static room to the moving game, so HUD text farther away is not taken for the border; ported from SHARINGAN, MIT). The webcam crop centres the streamer's face across (and keeps it 35-60% down), zooming into the box down to 70% when the face sits off-centre (`gameplay_regions_from_box(face=...)`; a hand-picked box looks for the steady face inside it). A webcam against the side of the frame, with only still room beside the face, reaches that side (no shelf line taken for its border). Letterbox bars are trimmed from the game crop via cropdetect. The clip editor keeps this layout: `Framing.layout = "gameplay"` + a `webcam` box (`editor_document.py`, `frontend/src/lib/editor/document.ts`; preview, browser export and server export share the same cut math), seeded at prepare time by `gameplay_framing()` in `editor_service.py` from the same planner
- "Ganho inicial" (`hook_intro` per task; omitted = `HOOK_FIRST_TEASER` with a hard cut): the AI hook line plays first, then a 0.5 s tape-rewind beat (`media/hook_rewind.py`) paints over a placeholder range appended to the teaser, so durations, captions and source maps stay in sync (`timeline.hook_rewind_point`)
- "Aplicar a todos" (`POST /tasks/{id}/settings` with `apply_to_existing`) saves the styling, sets the task
  "processing" and queues `regenerate_task_clips` on the worker: each clip is rendered again from its section
  (`ClipSource`, like the editor), keeping its id, moment and title, and saved in its own short transaction
  (the DB drops transactions idle for 5 min, `idle_in_transaction_session_timeout`). The page follows it
  ("Refazendo o clipe 3 de 10…"); at the end the task gets its previous status back. A clip that fails keeps its
  old version. Deleting a task waits at most 5 s for its row lock, then answers 409.
- "Editar título": `PATCH /tasks/{id}/clips/{clip_id}/title` `{"title": "...", "style": {...}}` (up to 64 letters, empty = no title; `style` as in `title_styles.py`) →
  `ClipEditingMixin.change_clip_title` renders the same cuts again with exactly that text, no AI; `carry_editor` keeps
  what the editor had prepared and drafted for the clip. Not on clips joined in the editor (`combined_*`). A title typed here
  stays in every later render even when the video was made with titles off (`generated_clips.title_shown`). The style (band, place, colour, size,
  duration) is kept for that clip alone (`generated_clips.title_style`, `editor_look.clip_title_style`; NULL = the video's)
  and wins over a title left in the editor's draft
- "Ajustar com IA": `POST /tasks/{id}/clips/{clip_id}/adjust` `{"instructions": "começa 3 s antes"}` → `ai.adjust_clip` returns new bounds/title/teaser (validated in `clip_review.apply_adjustment`, 15 s-3 min) and the clip is rendered again from the source (`ClipEditingMixin.adjust_clip_with_text`)
- Assembly show ("Bastidores", `components/app/assembly-show.tsx`): the clip really being made. The render reports each
  stage through `ShowReporter` (`src/show.py`; Redis `show:{task}` + SSE `show`, read on page load from
  `GET /tasks/{id}/show`): `momento` (the words around its start and end, the voice level per second) → `revisao` (the
  review's `{score, changes, notes, start_time, end_time}`) → `cortes` (ranges, teaser count, timed words, voice, caption
  and title look) → `trecho` (section download) → `enquadramento` (a 480p silent preview of the real cut and a
  filmstrip, served by `GET /tasks/{id}/show/{clip_key}/{preview.mp4|strip.jpg}`, plus the webcam/game regions) →
  `render` (`framing`: the crop read from the very ffmpeg expression, `reframing.crop_framing`; `render`: share done,
  from `run_ffmpeg_with_progress`) → `pronto` (the saved clip), with the task's queue of moments.
  `assembly-crew.ts` has the logic (pure, tested): `pace` walks the steps one at a time with a minimum time each
  (`DWELL`) and keeps the finished clip on screen before the next one; `headline`/`crewStatus` write the texts;
  `momentText` picks the excerpt (orange = the pick, blue = what the Revisor added). `assembly-canvas.ts` draws the stage
  (the film with the crop lit, the beam, the phone with layout, title and captions) and the timeline (whole clip, click or
  drag to seek). Assistir/Baixar and the queue covers use the task's saved clips. The preview `<video>` must stay laid
  out (Chrome never autoplays a `display:none` video). Files live in `TEMP_DIR/show/<task>` until the next clip/task end.
- **Clip end:** `extend_keep_ranges_to_sentence_boundary` looks up to 6 s ahead for the close of the sentence, else stops
  at a comma, a breath or a whole word; the padding never reaches the next word. Ranges handed to `create_optimized_clip`
  are final (it does not extend them again), so the saved record matches the file.
- Editor preparation (`prepare_editor`) makes each clip's source minutes once (`clean.mp4`, the export master) plus
  thumbnails, waveform and the gameplay framing. A clip of one straight stretch is copied, not encoded (`copy_clean`:
  H.264/AV1 up to 1080p, exact to the frame through the mp4 edit list; not in webcam layouts, whose search reads frames
  with OpenCV); several cuts are joined in one encode (`encode_clean`). Both take the levelled sound from the finished
  clip when its length matches. Measured on a 2min14 YouTube clip: 31 s → 3 s; 4 cuts, 1 min: 17 s → 8 s.
- On Windows a file being read cannot be replaced: the editor's status files go through `atomic_json`/`read_json` (`editor_document.py`),
  which try again, and a progress write that fails never stops the export. The app runs Python with `PYTHONUTF8=1` (`services.js`):
  in the PC's own encoding an "Á" in the user's folder or video title broke the editor, and an emoji in a caption broke the export.
- **Windows user names with an accent** ("C:\Users\Márcio"): `initdb` cannot make the database from such an install folder, so
  `services.js` `withPlainPath` lends it a plain path (a junction in ProgramData, gone when it ends). OpenCV on Windows cannot
  open such a path either (`imread`, cascades, YuNet; `VideoCapture` can): hand it the file's bytes (`face_detection.py`), since the
  failure is silent and every clip is cut in the middle. Test a new library that opens files with the app and its data in a "Márcio Ávila" folder.
- **The editor opens a clip like the ready one** (`editor_look.py`): every render saves its framing beside the clip
  (`save_clip_framing`, in `source_map.json`), and `asset.json` hands it to the page as `camera` (path of the crop's centre
  over the source clock, plus the slow push-in) and `split` (two boxes); the draft only holds the switches
  (`framing.follow`, `layout: "split"`), the caption template and the title. Zoom goes on top of the path; dragging
  sideways turns `follow` off at the place shown. The same math lives in `editor_document.py` (`camera_filter`,
  `split_geometry`) and `lib/editor/document.ts` (`cameraRect`, `splitTiles`); captions and title are drawn by the ready
  clips' own ASS code on export and mirrored in `lib/editor/render.ts` (fonts by `font_registry.font_metrics`).
- A clip's saved text may not match its timed words one for one (a word added or removed): `clip_editor._align_words` keeps the
  real time of every word both have. Cuts handed to `create_single_clip` are not extended to the sentence again.
- **Edits survive a new version of the clip:** `asset.json` carries `look` (`LOOK_VERSION`; raise it when what the editor
  shows changes). A prepared clip without it is refreshed when opened: what nobody touched takes the new look
  (`refresh_document`). "Aplicar a todos", "Editar título" and "Ajustar com IA" call `carry_editor`; with other cuts the
  draft waits in `carried.json` and is moved by when things are said (`move_document`). Joined clips (`combined_*`) are
  restyled from their own draft (`_restyle_joined_clip`), never from the source.
- **Downloaded video stays on the PC** (`source_parts.py`, desktop only: `SOURCE_PARTS_DAYS` 7, `SOURCE_PARTS_MAX_GB` 5,
  all of it goes when the disk has under 5 GB): each clip's section and whole videos under 20 min, so the editor,
  "Retomar" and adjustments do not download from YouTube again (8-30 s, and it sometimes refuses).
- The installer's `ffmpeg.exe` is the full build (`fetch-runtime.mjs` `replace`): it reads AV1, what YouTube sends, with
  dav1d; the essentials build has only libaom, almost 4x slower, which also slowed every clip. Opening a clip also prepares the next `EDITOR_PREFETCH_CLIPS`
  (default 2) in list order, one job at a time (`prefetch_next_clip`); opening an already prepared clip moves the
  window forward (the page calls `/editor/prepare` on ready clips too).
- **Video defaults** (Configurações → "Padrões para novos vídeos", `users.video_defaults` JSONB, camelCase keys,
  `frontend/src/lib/video-defaults.ts`; read/written by `/api/preferences`): `clipCount` (null = automatic, or 5/10/15/20:
  the AI is asked for that many, `ai.clip_count_targets`), `strictness` (`more`: automatic ~1 per 3 min and live min
  score 5; `balanced`: as before; `best`: video keeps virality 70+ but at least 3, `task_service.strongest_segments`,
  live min score 8), `clipDuration`, `outputFormat`, `titleOverlay` (false: the hook title is not drawn, still saved),
  `hookIntro`; desktop only `exportDir` (a copy of every finished cut in `<dir>/<video title>/NN - <title>.mp4`,
  `desktop.export_clip`, picked through the Electron bridge `window.kortesDesktop` in `desktop/src/preload.js`) and
  `notifyDesktop` (a Windows notice on `clip_ready` when the app is not in front, `lib/desktop-notify.ts`). The home
  form starts from them; `create_task` fills in what a request leaves out (API, MCP) and stores `clip_count`,
  `strictness`, `title_overlay` in the task's source metadata.
- Clip extras (on demand, nothing stored): `GET /tasks/{id}/clips/{clip_id}/cover[/suggest]` renders a cover JPEG (`media/covers.py`), `POST /tasks/{id}/clips/{clip_id}/post-texts` writes TikTok/Instagram/YouTube copy (`ai.generate_post_texts`, owner only)

## iOS App

A native iOS app ships on the App Store
(https://apps.apple.com/us/app/supoclip/id6784760040, app id `6784760040`). Its
source lives outside this repo. It talks to the hosted API and bills through
RevenueCat, which is what `frontend/src/app/api/billing/revenuecat-webhook/`
serves; App Store subscribers are blocked from Stripe checkout/portal by the
"managed through the App Store" guard in the billing routes. The www references
the app via `APP_STORE_ID`/`APP_STORE_URL` in `frontend/src/lib/site.ts`
(Smart App Banner meta, JSON-LD `MobileApplication`, hero badge, footer link).

## YouTube Downloads

`YOUTUBE_DOWNLOAD_PROVIDER` accepts `yt_dlp` (free default) or `apify`.
Apify requires `APIFY_API_TOKEN` and explicit worker configuration. Each provider
falls back to the other when available. Paid worker identities belong in private
environment configuration. See `backend/README.md` for setup.

## MCP Server

`mcp/` is a standalone [MCP](https://modelcontextprotocol.io) server
(`supoclip-mcp`, Python/FastMCP, stdio) that exposes SupoClip to MCP clients
(Claude Desktop/Code, Cursor, …). It is a thin client over the REST API.

- **Default target:** the hosted API `https://api.supoclip.com`. Override with
  `SUPOCLIP_API_URL` for self-hosting (e.g. `http://localhost:8000`).
- **Auth:** a per-user API key in `SUPOCLIP_API_KEY` (see API keys above).
  Self-hosters may instead use `SUPOCLIP_USER_ID` (+ `SUPOCLIP_AUTH_SECRET` when
  signing is enforced).
- **Tools:** create/list/get/wait/cancel/resume/delete tasks, list/download/
  export clips, and public discovery (templates, transitions, fonts, B-roll).
- Run with `cd mcp && uv run supoclip-mcp`. Details in `mcp/README.md`.
