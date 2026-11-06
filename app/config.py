"""Settings loaded from environment / .env. See .env.example."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = ""
    ai_mock: bool = True

    max_upload_mb: int = 25
    max_uncompressed_mb: int = 200
    max_zip_entries: int = 500
    lo_timeout_s: int = 60
    job_ttl_hours: int = 24

    font_min_pt: float = 11.0
    margin_min_in: float = 0.5
    page_reduction_target: float = 0.30

    jobs_dir: Path = Path("./var/jobs")
    rulebooks_dir: Path = Path("./rulebooks")
    skin_path: Path = Path("./skin/template.docx")

    levels: tuple[str, ...] = ("K", "A", "B", "C", "D")
    subjects: tuple[str, ...] = ("ELA",)  # ELA only for the POC (decision U4)


settings = Settings()
