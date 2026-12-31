from dotenv import load_dotenv
import os

from .runtime_settings import get_cached_setting, setting_prefers_admin

# Kortes Desktop gets its whole configuration from the launcher; a stray .env
# (e.g. a developer's checkout) must not switch its AI or keys.
if os.getenv("KORTES_EDITION", "").strip().lower() != "desktop":
    load_dotenv()

_config_override = None
LOCAL_OLLAMA_BASE_URL = "http://localhost:11434/v1"
DOCKER_OLLAMA_BASE_URL = "http://host.docker.internal:11434/v1"


def env_or_default(name: str, default: str) -> str:
    """Read an env var, treating an empty value as unset.

    Hosts such as Coolify pass every variable declared in their UI to every
    service, so numeric settings left blank arrive as "" instead of missing.
    """
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip()


class Config:
    def __init__(self):
        self.openai_api_key = self._get_runtime_setting("OPENAI_API_KEY")
        self.openai_base_url = self._get_runtime_setting("OPENAI_BASE_URL")
        self.openrouter_api_key = self._get_runtime_setting("OPENROUTER_API_KEY")
        self.openrouter_fallback_model = self._get_optional_env("OPENROUTER_FALLBACK_MODEL") or "openai/gpt-6-luna"
        self.anthropic_api_key = self._get_runtime_setting("ANTHROPIC_API_KEY")
        self.google_api_key = self._get_runtime_setting("GOOGLE_API_KEY")
        self.youtube_data_api_key = self._get_runtime_setting("YOUTUBE_DATA_API_KEY")
        self.ollama_base_url = self._get_runtime_setting("OLLAMA_BASE_URL")
        self.ollama_api_key = self._get_runtime_setting("OLLAMA_API_KEY")

        self.whisper_model = os.getenv("WHISPER_MODEL") or os.getenv("WHISPER_MODEL_SIZE", "base")
        # "openai" (openai-whisper) or "faster" (faster-whisper, int8 on the CPU: Kortes Desktop)
        self.whisper_engine = os.getenv("WHISPER_ENGINE", "openai").strip().lower()
        self.transcription_provider = self._normalize_transcription_provider(
            os.getenv("TRANSCRIPTION_PROVIDER", "assemblyai")
        )
        # Empty means auto-detect the spoken language; otherwise an AssemblyAI
        # language code such as "es" or "en_us" forces it.
        self.transcription_language = self._normalize_transcription_language(
            os.getenv("TRANSCRIPTION_LANGUAGE")
        )
        self.llm = self._get_runtime_setting("LLM") or self._infer_default_llm()
        # Optional separate model for the cross-window candidate rerank pass.
        self.rerank_llm = self._get_optional_env("RERANK_LLM") or self.llm
        self.assembly_ai_api_key = self._get_runtime_setting("ASSEMBLY_AI_API_KEY")
        # Other AssemblyAI accounts to try, in order, when the primary key is
        # rejected (invalid, out of balance, rate limited) or the API is down.
        self.assembly_ai_fallback_api_keys = self._get_csv_env("ASSEMBLY_AI_FALLBACK_API_KEYS", [])
        self.assembly_ai_http_timeout_seconds = int(
            env_or_default("ASSEMBLY_AI_HTTP_TIMEOUT_SECONDS", "900")
        )
        self.pexels_api_key = self._get_runtime_setting("PEXELS_API_KEY")
        self.apify_api_token = self._get_runtime_setting("APIFY_API_TOKEN")
        self.youtube_download_provider = self._normalize_youtube_download_provider(
            os.getenv("YOUTUBE_DOWNLOAD_PROVIDER", "yt_dlp")
        )
        self.youtube_metadata_provider = self._normalize_youtube_metadata_provider(
            os.getenv("YOUTUBE_METADATA_PROVIDER", "yt_dlp")
        )
        # Datacenter IPs are often met with YouTube's bot check; a logged-in
        # cookies.txt (Netscape format) and/or a proxy let yt-dlp through.
        self.ytdlp_cookies_file = self._get_optional_env("YTDLP_COOKIES_FILE")
        self.ytdlp_proxy = self._get_optional_env("YTDLP_PROXY")
        # Download cap: clips render at 1080x1920, so larger sources mostly cost
        # bandwidth, disk and render time. 0 removes the limit.
        self.ytdlp_max_height = max(0, int(env_or_default("YTDLP_MAX_HEIGHT", "1080")))
        self.ytdlp_max_fps = max(0, int(env_or_default("YTDLP_MAX_FPS", "60")))
        # Long YouTube videos: download the audio first (transcription and the
        # AI only need sound), then only the minutes each clip shows.
        self.youtube_partial_download = self._get_bool_env("YOUTUBE_PARTIAL_DOWNLOAD", True)
        self.youtube_partial_download_min_seconds = max(
            0, int(env_or_default("YOUTUBE_PARTIAL_DOWNLOAD_MIN_SECONDS", "1200"))
        )
        # Kortes Desktop keeps what it downloaded for a few days, so the editor opens
        # without downloading it again (source_parts.py). 0 days = delete after the cut.
        on_desktop = (os.getenv("KORTES_EDITION") or "").strip().lower() == "desktop"
        self.source_parts_days = max(0, int(env_or_default("SOURCE_PARTS_DAYS", "7" if on_desktop else "0")))
        self.source_parts_max_gb = max(1, int(env_or_default("SOURCE_PARTS_MAX_GB", "5")))
        # Final review: one AI call per rendered clip that fixes a weak hook,
        # missing context, a dead start or an ending cut mid-reaction.
        self.clip_review_enabled = self._get_bool_env("CLIP_REVIEW_ENABLED", True)
        # Opening a clip in the editor also prepares the next ones in the list,
        # one at a time, so moving to them is instant (0 turns it off).
        self.editor_prefetch_clips = max(0, int(env_or_default("EDITOR_PREFETCH_CLIPS", "2")))
        # Live clipping: a live link records in short pieces kept only for a
        # few minutes; moments become clips while the stream goes on.
        self.live_clipping_enabled = self._get_bool_env("LIVE_CLIPPING_ENABLED", True)
        self.live_max_concurrent = max(1, int(env_or_default("LIVE_MAX_CONCURRENT", "2")))
        # Kortes Desktop looks more often (its AI has no per-call cost to the customer):
        # a moment is cut about a minute after it ends instead of two or three.
        quick_live = (os.getenv("KORTES_EDITION") or "").strip().lower() == "desktop"
        self.live_piece_seconds = max(10, int(env_or_default("LIVE_PIECE_SECONDS", "20" if quick_live else "30")))
        self.live_buffer_max_seconds = max(300, int(env_or_default("LIVE_BUFFER_MAX_SECONDS", "1200")))
        self.live_analysis_interval_seconds = max(30, int(env_or_default("LIVE_ANALYSIS_INTERVAL_SECONDS", "60" if quick_live else "120")))
        self.live_min_score = max(1, min(10, int(env_or_default("LIVE_MIN_SCORE", "6"))))
        # A safety cap only: what limits a live's cuts is the minimum score.
        self.live_max_clips = max(1, int(env_or_default("LIVE_MAX_CLIPS", "100")))
        # The live's public chat (no login): laughter or everybody writing the same
        # thing at once makes the AI look at that moment right away.
        self.live_chat_enabled = self._get_bool_env("LIVE_CHAT_ENABLED", True)
        self.live_max_height = max(0, int(env_or_default("LIVE_MAX_HEIGHT", "1080")))
        # Each clip keeps its own minutes of video for later edits this long.
        self.live_archive_days = max(1, int(env_or_default("LIVE_ARCHIVE_DAYS", "7")))
        # Clips keep the source frame rate up to this cap (30 restores the old
        # fixed 30 fps output; higher rates roughly double render time).
        self.max_output_fps = max(1, int(env_or_default("MAX_OUTPUT_FPS", "60")))
        self.apify_youtube_default_quality = self._normalize_apify_quality(
            os.getenv("APIFY_YOUTUBE_DEFAULT_QUALITY", "1080")
        )
        self.apify_youtube_downloader_actor = os.getenv(
            "APIFY_YOUTUBE_DOWNLOADER_ACTOR", ""
        ).strip()
        self.apify_run_timeout_seconds = int(
            env_or_default("APIFY_RUN_TIMEOUT_SECONDS", "3600")
        )
        # Long videos at >1080p don't finish within the Apify run timeout.
        self.apify_long_video_seconds = int(
            env_or_default("APIFY_LONG_VIDEO_SECONDS", "1800")
        )

        # Kortes Desktop runs on the customer's PC: 10 h, the license's token quota is the real limit.
        desktop_edition = (os.getenv("KORTES_EDITION") or "").strip().lower() == "desktop"
        self.max_video_duration = int(
            env_or_default("MAX_VIDEO_DURATION", "36000" if desktop_edition else "5400")
        )
        # YouTube sources can be longer on paid tiers. Uploads continue to use
        # max_video_duration regardless of plan.
        self.pro_youtube_max_video_duration = int(
            env_or_default("PRO_YOUTUBE_MAX_VIDEO_DURATION", str(self.max_video_duration))
        )
        self.scale_youtube_max_video_duration = int(
            env_or_default("SCALE_YOUTUBE_MAX_VIDEO_DURATION", "10800")
        )
        self.max_video_upload_bytes = int(
            env_or_default("MAX_VIDEO_UPLOAD_BYTES", "12000000000")
        )
        self.output_dir = os.getenv("OUTPUT_DIR", "outputs")

        # Automatic "Cortes por vídeo": about one clip per 5 minutes, up to this.
        # Kortes Desktop goes to 20 (a long podcast has more than 10 good moments).
        self.max_clips = int(env_or_default("MAX_CLIPS", "20" if desktop_edition else "10"))
        self.clip_duration = int(env_or_default("CLIP_DURATION", "30"))  # seconds

        self.temp_dir = os.getenv("TEMP_DIR", "temp")
        self.media_storage = os.getenv("MEDIA_STORAGE", "local").strip().lower()
        if self.media_storage not in {"local", "s3"}:
            raise ValueError("MEDIA_STORAGE must be local or s3")
        self.media_s3_bucket = self._get_optional_env("MEDIA_S3_BUCKET")
        self.media_s3_prefix = os.getenv("MEDIA_S3_PREFIX", "media").strip().strip("/") or "media"
        self.media_s3_region = os.getenv("MEDIA_S3_REGION") or os.getenv("AWS_REGION", "eu-north-1")
        self.media_s3_endpoint = self._get_optional_env("MEDIA_S3_ENDPOINT")
        self.media_s3_access_key = self._get_optional_env("MEDIA_S3_ACCESS_KEY_ID")
        self.media_s3_secret_key = self._get_optional_env("MEDIA_S3_SECRET_ACCESS_KEY")
        self.media_s3_session_token = self._get_optional_env("MEDIA_S3_SESSION_TOKEN")
        self.media_url_ttl_seconds = min(3600, max(60, int(env_or_default("MEDIA_URL_TTL_SECONDS", "900"))))
        self.media_cache_ttl_seconds = max(14400, int(env_or_default("MEDIA_CACHE_TTL_SECONDS", "86400")))
        self.media_orphan_grace_seconds = max(86400, int(env_or_default("MEDIA_ORPHAN_GRACE_SECONDS", "86400")))
        # Uploaded source videos are kept while their task exists so clips can be
        # re-edited. A positive value deletes them once every task using them is
        # older than this many days; 0 keeps them forever.
        self.source_video_retention_days = max(0, int(env_or_default("SOURCE_VIDEO_RETENTION_DAYS", "0")))
        self.media_upload_concurrency = max(1, int(env_or_default("MEDIA_UPLOAD_CONCURRENCY", "3")))
        self.media_upload_daily_limit = max(1, int(env_or_default("MEDIA_UPLOAD_DAILY_LIMIT", "20")))
        if self.media_storage == "s3" and not self.media_s3_bucket:
            raise ValueError("MEDIA_S3_BUCKET is required with MEDIA_STORAGE=s3")

        # Redis configuration
        self.redis_host = os.getenv("REDIS_HOST", "localhost")
        self.redis_port = int(env_or_default("REDIS_PORT", "6379"))
        self.redis_password = self._get_optional_env("REDIS_PASSWORD")

        # Fail-safe: queued tasks should not stay queued forever
        self.queued_task_timeout_seconds = int(
            env_or_default("QUEUED_TASK_TIMEOUT_SECONDS", "180")
        )
        # Fail-safe: processing tasks whose worker died mid-run should not stay
        # "processing" forever. Default comfortably exceeds arq's job_timeout so
        # a legitimately long job is never falsely swept into "error".
        self.processing_task_timeout_seconds = int(
            env_or_default("PROCESSING_TASK_TIMEOUT_SECONDS", "14400")
        )

        # One render job per clip on the render queue (served by the
        # render-worker service and any helper machines) instead of rendering
        # every clip inside the task's own job.
        self.clip_render_queue = self._get_bool_env("CLIP_RENDER_QUEUE", False)

        self.self_host = self._get_bool_env("SELF_HOST", True)
        # Kortes Desktop: one person on their own PC. AI through a license on
        # the license server, transcription with AssemblyAI (the customer's key)
        # falling back to local Whisper, and no accounts, billing, social
        # publishing, API keys or admin (see desktop.py and main.py).
        self.edition = (os.getenv("KORTES_EDITION") or "web").strip().lower()
        self.desktop = self.edition == "desktop"
        self.license_server_url = (
            os.getenv("KORTES_LICENSE_URL") or "https://gemini.kikito.site/v1"
        ).strip().rstrip("/")
        # Support messages and announcements ("Novidades") live on the Kortes site.
        self.kortes_site_url = (
            os.getenv("KORTES_SITE_URL") or "https://kortes.com.br"
        ).strip().rstrip("/")
        self.transcription_fallback = (
            os.getenv("TRANSCRIPTION_FALLBACK") or ("whisper" if self.desktop else "")
        ).strip().lower()
        if self.desktop:
            # As long as a worker job may take (10 h): a video waiting for another one's
            # transcription must not be called stuck after 4 h.
            if not os.getenv("PROCESSING_TASK_TIMEOUT_SECONDS"):
                self.processing_task_timeout_seconds = 36600
            # The license is the AI key: model "kortes" on the license server.
            self.llm = self._get_runtime_setting("LLM") or "openai:kortes"
            self.openai_base_url = self.openai_base_url or self.license_server_url
            # Kortes is Brazilian: transcribe in Portuguese unless told otherwise
            # (TRANSCRIPTION_LANGUAGE=auto detects). Auto-detect on a live's 20 s
            # pieces, game noise or music often picked another language and the
            # captions came out garbled; titles and texts follow the same language.
            if os.getenv("TRANSCRIPTION_LANGUAGE") is None:
                self.transcription_language = "pt"
        self.monetization_enabled = not self.self_host
        self.backend_auth_secret = self._get_optional_env("BACKEND_AUTH_SECRET")
        self.allow_unsigned_backend_auth = self._get_bool_env(
            "ALLOW_UNSIGNED_BACKEND_AUTH", False
        )
        self.auth_signature_ttl_seconds = int(
            env_or_default("AUTH_SIGNATURE_TTL_SECONDS", "300")
        )
        self.free_plan_task_limit = int(env_or_default("FREE_PLAN_TASK_LIMIT", "10"))
        self.pro_plan_task_limit = int(env_or_default("PRO_PLAN_TASK_LIMIT", "50"))
        self.scale_plan_task_limit = int(env_or_default("SCALE_PLAN_TASK_LIMIT", "300"))
        self.cors_origins = self._get_csv_env(
            "CORS_ORIGINS",
            [
                "http://localhost:3107",
                "http://sp.localhost:3107",
            ],
        )
        self.aws_region = self._get_optional_env("AWS_REGION")
        self.aws_access_key_id = self._get_optional_env("AWS_ACCESS_KEY_ID")
        self.aws_secret_access_key = self._get_optional_env("AWS_SECRET_ACCESS_KEY")
        self.ses_from_email = os.getenv(
            "SES_FROM_EMAIL", "SupoClip <onboarding@example.com>"
        )
        self.app_base_url = (
            self._get_optional_env("NEXT_PUBLIC_APP_URL") or "http://localhost:3107"
        ).rstrip("/")
        self.discord_feedback_webhook_url = self._get_optional_env("DISCORD_FEEDBACK_WEBHOOK_URL")
        self.discord_sales_webhook_url = self._get_optional_env("DISCORD_SALES_WEBHOOK_URL")

        # Social publishing. Each provider needs an OAuth app registered by the
        # operator; users then connect their own accounts through that app.
        self.youtube_oauth_client_id = self._get_optional_env(
            "YOUTUBE_OAUTH_CLIENT_ID"
        ) or self._get_optional_env("GOOGLE_OAUTH_CLIENT_ID")
        self.youtube_oauth_client_secret = self._get_optional_env(
            "YOUTUBE_OAUTH_CLIENT_SECRET"
        ) or self._get_optional_env("GOOGLE_OAUTH_CLIENT_SECRET")
        self.tiktok_client_key = self._get_optional_env("TIKTOK_CLIENT_KEY")
        self.tiktok_client_secret = self._get_optional_env("TIKTOK_CLIENT_SECRET")
        self.instagram_app_id = self._get_optional_env(
            "INSTAGRAM_APP_ID"
        ) or self._get_optional_env("META_APP_ID")
        self.instagram_app_secret = self._get_optional_env(
            "INSTAGRAM_APP_SECRET"
        ) or self._get_optional_env("META_APP_SECRET")
        # OAuth callbacks and public media fetches (Instagram pulls the video
        # from a URL) both go through the frontend, so they default to the
        # public app URL.
        self.social_oauth_redirect_base_url = (
            self._get_optional_env("SOCIAL_OAUTH_REDIRECT_BASE_URL")
            or self.app_base_url
        ).rstrip("/")
        self.social_public_media_base_url = (
            self._get_optional_env("SOCIAL_PUBLIC_MEDIA_BASE_URL")
            or self.app_base_url
        ).rstrip("/")
        self.social_metrics_refresh_hours = float(
            env_or_default("SOCIAL_METRICS_REFRESH_HOURS", "6")
        )
        self.social_metrics_max_post_age_days = int(
            env_or_default("SOCIAL_METRICS_MAX_POST_AGE_DAYS", "60")
        )
        self.social_performance_min_posts = int(
            env_or_default("SOCIAL_PERFORMANCE_MIN_POSTS", "3")
        )
        self.social_publish_max_attempts = int(
            env_or_default("SOCIAL_PUBLISH_MAX_ATTEMPTS", "3")
        )
        # Who may use social publishing: "all", "admins" (admins plus the
        # allowlist below, for a gated rollout) or "off".
        self.social_publishing_access = (
            os.getenv("SOCIAL_PUBLISHING_ACCESS", "all").strip().lower() or "all"
        )
        if self.social_publishing_access not in {"all", "admins", "off"}:
            raise ValueError("SOCIAL_PUBLISHING_ACCESS must be all, admins or off")
        self.social_publishing_allowed_emails = frozenset(
            email.strip().lower()
            for email in os.getenv("SOCIAL_PUBLISHING_ALLOWED_EMAILS", "").split(",")
            if email.strip()
        )
        self.default_processing_mode = os.getenv("DEFAULT_PROCESSING_MODE", "fast")
        self.fast_mode_max_clips = int(env_or_default("FAST_MODE_MAX_CLIPS", "20" if desktop_edition else "10"))
        # universal-2 is AssemblyAI's cheaper model; "universal" maps to universal-3-pro.
        self.fast_mode_transcript_model = env_or_default(
            "FAST_MODE_TRANSCRIPT_MODEL", "universal-2"
        )
        # Open clips with the AI-picked hook line as a short cold-open teaser.
        self.hook_first_teaser = self._get_bool_env("HOOK_FIRST_TEASER", True)
        # Cut between speakers on multi-person wide shots using diarization.
        self.speaker_framing = self._get_bool_env("SPEAKER_FRAMING", True)

    def max_youtube_video_duration_for_plan(
        self, plan: str | None, subscription_status: str | None
    ) -> int:
        """Return the YouTube duration cap granted by an active entitlement."""
        if (subscription_status or "").lower() not in {"active", "trialing"}:
            return self.max_video_duration

        if (plan or "").lower() == "scale":
            return self.scale_youtube_max_video_duration
        if (plan or "").lower() == "pro":
            return self.pro_youtube_max_video_duration
        return self.max_video_duration

    @staticmethod
    def _get_optional_env(name: str):
        value = os.getenv(name)
        if value is None:
            return None

        normalized = value.strip()
        return normalized or None

    @classmethod
    def _get_runtime_setting(cls, name: str):
        env_value = cls._get_optional_env(name)
        admin_value = get_cached_setting(name)
        if admin_value and setting_prefers_admin(name):
            return admin_value
        return env_value or admin_value

    def as_runtime_settings(self) -> dict[str, str | None]:
        return {
            "ASSEMBLY_AI_API_KEY": self.assembly_ai_api_key,
            "LLM": self.llm,
            "OPENAI_API_KEY": self.openai_api_key,
            "OPENAI_BASE_URL": self.openai_base_url,
            "OPENROUTER_API_KEY": self.openrouter_api_key,
            "GOOGLE_API_KEY": self.google_api_key,
            "ANTHROPIC_API_KEY": self.anthropic_api_key,
            "OLLAMA_BASE_URL": self.ollama_base_url,
            "OLLAMA_API_KEY": self.ollama_api_key,
            "YOUTUBE_DATA_API_KEY": self.youtube_data_api_key,
            "APIFY_API_TOKEN": self.apify_api_token,
            "PEXELS_API_KEY": self.pexels_api_key,
        }

    @staticmethod
    def _get_bool_env(name: str, default: bool) -> bool:
        value = os.getenv(name)
        if value is None:
            return default
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        return default

    @staticmethod
    def _get_csv_env(name: str, default: list[str]) -> list[str]:
        value = os.getenv(name)
        if not value:
            return default
        return [item.strip() for item in value.split(",") if item.strip()]

    @staticmethod
    def _normalize_apify_quality(value: str | None) -> str:
        normalized = (value or "").strip()
        if normalized in {"360", "480", "720", "1080", "1440", "2160"}:
            return normalized
        return "1080"

    @staticmethod
    def _normalize_transcription_provider(value: str | None) -> str:
        normalized = (value or "").strip().lower().replace("-", "_")
        if normalized in ("whisper", "youtube_captions"):
            return normalized
        return "assemblyai"

    @staticmethod
    def _normalize_transcription_language(value: str | None) -> str:
        normalized = (value or "").strip().lower().replace("-", "_")
        return "" if normalized in ("", "auto") else normalized

    @staticmethod
    def _normalize_youtube_metadata_provider(value: str | None) -> str:
        normalized = (value or "").strip().lower()
        if normalized == "youtube_data_api":
            return "youtube_data_api"
        return "yt_dlp"

    @staticmethod
    def _normalize_youtube_download_provider(value: str | None) -> str:
        normalized = (value or "").strip().lower().replace("-", "_")
        if normalized == "apify":
            return normalized
        return "yt_dlp"

    def resolve_youtube_data_api_key(self) -> str | None:
        return self.youtube_data_api_key or self.google_api_key

    def resolve_ollama_base_url(self) -> str:
        return self.ollama_base_url or self._default_ollama_base_url()

    @staticmethod
    def _default_ollama_base_url() -> str:
        if os.path.exists("/.dockerenv"):
            return DOCKER_OLLAMA_BASE_URL
        return LOCAL_OLLAMA_BASE_URL

    def _infer_default_llm(self) -> str:
        """
        Infer a usable default model based on whichever API key is present.
        Falls back to Google for backward compatibility.
        """
        if self.google_api_key:
            return "google-gla:gemini-3-flash-preview"
        if self.openai_api_key:
            return "openai:gpt-5.2"
        if self.anthropic_api_key:
            return "anthropic:claude-4-sonnet"
        if self.openrouter_api_key:
            return "openrouter:anthropic/claude-sonnet-5.5"
        return "google-gla:gemini-3-flash-preview"


def get_config() -> Config:
    override = _config_override
    if override is not None:
        return override
    return Config()


def set_config_override(config: Config | None) -> None:
    global _config_override
    _config_override = config
