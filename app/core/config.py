from functools import lru_cache

from pydantic import Field, SecretStr
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):

    app_name: str = "Local AI Server"
    app_version: str = "0.1.0"

    api_v1_prefix: str = "/api/v1"

    default_model: str = "qwen2.5:3b"
    ollama_base_url: str = "http://localhost:11434"
    default_timezone: str = "Asia/Kolkata"
    searxng_base_url: str = "http://127.0.0.1:8080"

    default_temperature: float = Field(default=0.7, ge=0, le=2)

    database_url: SecretStr | None = None

    # Per-run Excel report delivery through Gmail SMTP.
    job_report_email_enabled: bool = False
    job_report_email_to: str | None = None
    gmail_smtp_host: str = "smtp.gmail.com"
    gmail_smtp_port: int = Field(default=587, ge=1, le=65535)
    gmail_smtp_username: str | None = None
    gmail_smtp_app_password: SecretStr | None = None
    gmail_smtp_from_name: str = "Home AI Job Assistant"
    # Tailored resumes (ZIP) attached to the discovery report.
    job_report_attach_resumes: bool = True
    job_report_resume_min_score: int = Field(default=50, ge=0, le=100)
    job_report_resume_max_per_run: int = Field(default=15, ge=1, le=50)
    job_report_resume_wait_minutes: int = Field(default=45, ge=1, le=720)
    job_report_attachment_max_mb: int = Field(default=18, ge=1, le=24)
    resume_auto_company_research: bool = False
    resume_date_format: str = Field(default="mm/yyyy", pattern="^(mm/yyyy|mon_yyyy)$")
    resume_paper_size: str = Field(default="auto", pattern="^(auto|a4|letter)$")

    # Story Studio voice generation; assets and outputs stay outside the repository.
    story_studio_piper_executable: Path = Path(
        "/home/raj/homeai-story-studio/voice/.venv/bin/piper"
    )
    story_studio_voice_model: Path = Path(
        "/home/raj/homeai-story-studio/voice/en_US-lessac-medium.onnx"
    )
    story_studio_ffmpeg_binary: str = "ffmpeg"
    # Blender animation renderer. Disabled until the external Hero Boy scene is verified.
    story_studio_blender_enabled: bool = False
    story_studio_blender_executable: Path = Path("/usr/bin/blender")
    story_studio_blender_scene: Path = Path("/home/raj/homeai-story-studio/scenes/hero_boy_studio_v5.blend")
    story_studio_blender_script: Path = Path("scripts/story_studio_blender_render.py")
    story_studio_blender_timeout_seconds: int = Field(default=1800, ge=60, le=7200)
    story_studio_voice_output_dir: Path = Path(
        "/home/raj/homeai-story-studio/voice/generated"
    )
    story_studio_voice_timeout_seconds: int = Field(default=120, ge=10, le=600)
    story_studio_voice_pitch_semitones: float = Field(default=3.0, ge=-12, le=12)
    story_studio_voice_speed: float = Field(default=1.1, ge=0.5, le=2.0)

    # Local Stable Diffusion.cpp server; bind the engine to loopback on the Dell.
    story_studio_image_base_url: str = "http://127.0.0.1:8368"
    story_studio_image_api_key: SecretStr | None = None
    story_studio_image_timeout_seconds: int = Field(default=600, ge=60, le=1800)
    story_studio_image_width: int = Field(default=512, ge=256, le=1024)
    story_studio_image_height: int = Field(default=512, ge=256, le=1024)
    story_studio_image_steps: int = Field(default=15, ge=5, le=50)
    story_studio_image_sampler: str = "euler_a"
    story_studio_default_visual_style: str = "cinematic stylized 3D animation"

    # Cutout Tales (GrowKaz-style cutout explainers). Runs on this host via tools/growkaz_cutout.
    cutout_tales_tool_dir: Path = Path(__file__).resolve().parents[2] / "tools" / "growkaz_cutout"
    cutout_tales_python: Path | None = None  # default: <tool_dir>/.venv/bin/python
    cutout_tales_output_dir: Path = Path("/home/raj/homeai-cutout-tales/jobs")
    cutout_tales_voice_engine: str = Field(default="piper", pattern="^(piper|kokoro)$")
    cutout_tales_kokoro_dir: Path | None = None
    cutout_tales_kokoro_voice: str = "am_michael"
    cutout_tales_music_path: Path | None = None  # optional royalty-free bed, ducked under the voice
    cutout_tales_llm_model: str = "qwen3:8b"
    cutout_tales_max_script_chars: int = Field(default=6000, ge=200, le=20000)
    cutout_tales_stage_timeout_seconds: int = Field(default=3600, ge=60, le=14400)

    # Private resume artefacts; never place these under the public web directory.
    resume_storage_dir: Path = Path("data/private/resumes")
    resume_latex_engine: str = "lualatex"
    resume_latex_timeout_seconds: int = Field(default=75, ge=10, le=180)
    resume_company_research_cache_days: int = Field(default=10, ge=1, le=30)
    resume_company_research_results_per_query: int = Field(default=5, ge=1, le=10)

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )
    model_reasoning: dict[str, bool | str] = {
        "qwen3:8b": "low",
        "qwen3.5:4b": "low",
        "qwen2.5:3b": False,
        "llama3:8b": False,
    }

    num_predict: int = Field(default=2048, ge=1, le=8192)
    embedding_model: str = "nomic-embed-text"
    embedding_dimensions: int = 768
    memory_top_k: int = 5
    memory_min_similarity: float = 0.55
    # Automatic memory extraction
    memory_extraction_enabled: bool = True
    memory_extraction_model: str = "qwen2.5:3b"
    memory_extraction_temperature: float = 0.0

    # Notification
    # Web Push notifications
    web_push_enabled: bool = False
    vapid_public_key: str | None = None
    vapid_private_key: SecretStr | None = None
    vapid_subject: str = "mailto:admin@localhost"

    notification_poll_interval: int = 5
    notification_max_retries: int = 5

    # Notification API authentication
    notification_api_token: SecretStr | None = None

    # Dispatcher
    notification_poll_interval: int = 5
    notification_max_retries: int = 5

    # Browser PWA authentication
    pwa_pairing_token: SecretStr | None = None
    pwa_session_secret: SecretStr | None = None
    pwa_session_ttl_seconds: int = 2592000
    pwa_allowed_origin: str | None = None

    # Job discovery defaults: two daily runs (12:00 and 20:00) in the user's configured timezone.
    job_discovery_schedule_enabled: bool = True
    job_discovery_cron: str = "0 12,20 * * *"
    job_discovery_timezone: str = "Asia/Kolkata"
    job_discovery_results_per_query: int = Field(default=15, ge=1, le=20)
    job_discovery_max_search_queries: int = Field(default=40, ge=10, le=40)
    job_discovery_funding_research_enabled: bool = True
    job_discovery_funding_company_limit: int = Field(default=5, ge=0, le=5)
    # Additional public remote-job providers; polling state is persisted.
    job_discovery_jobicy_enabled: bool = True
    job_discovery_jobicy_poll_interval_hours: int = Field(default=1, ge=1, le=24)
    job_discovery_jobicy_max_jobs: int = Field(default=100, ge=1, le=100)
    job_discovery_remotive_enabled: bool = True
    # Remotive terms permit no more than four API requests per day.
    job_discovery_remotive_poll_interval_hours: int = Field(default=6, ge=6, le=24)
    job_discovery_remotive_max_jobs: int = Field(default=100, ge=1, le=100)
    job_discovery_public_feeds_enabled: bool = True
    # Maximum unique job pages to fetch per run (separate from HR research pages).
    job_discovery_ats_boards_enabled: bool = True
    job_discovery_ats_max_candidates: int = Field(default=80, ge=0, le=150)
    job_discovery_max_jobs: int = Field(default=150, ge=1, le=200)
    job_discovery_search_concurrency: int = Field(default=4, ge=1, le=8)
    job_discovery_fetch_concurrency: int = Field(default=5, ge=1, le=8)
    job_discovery_llm_enabled: bool = True
    job_discovery_llm_model: str = "qwen3.5:4b"
    job_discovery_llm_max_pages: int = Field(default=10, ge=0, le=40)
    job_discovery_llm_timeout_seconds: int = Field(default=90, ge=10, le=180)
    # Keep extraction context modest for local GPUs; other Ollama tasks retain model defaults.
    job_discovery_llm_context_tokens: int = Field(default=8192, ge=2048, le=32768)
    job_discovery_llm_timeout_circuit_breaker_threshold: int = Field(default=2, ge=1, le=5)
    job_discovery_hr_research_enabled: bool = True
    job_discovery_hr_company_limit: int = Field(default=5, ge=0, le=15)
    job_discovery_hr_pages_per_company: int = Field(default=2, ge=0, le=3)

    # Local smart-home integration. Credentials remain in the external file;
    # never copy the local key into the database or browser configuration.
    smart_home_enabled: bool = True
    smart_home_credentials_file: Path | None = None
    # Stable Wi-Fi hardware address used to rediscover the bulb after DHCP changes.
    smart_home_device_mac: str | None = None
    # Hard deadline for each discovery operation (including protocol probes).
    smart_home_discovery_timeout_seconds: int = Field(default=18, ge=5, le=60)
    smart_home_scan_timeout_seconds: int = Field(default=2, ge=1, le=5)
    smart_home_scan_concurrency: int = Field(default=32, ge=1, le=64)


@lru_cache
def get_settings() -> Settings:
    return Settings()
