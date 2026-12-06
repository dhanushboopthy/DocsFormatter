"""Settings loaded from environment / .env. See .env.example."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = ""
    ai_mock: bool = True
    ai_timeout_s: float = 60.0

    max_upload_mb: int = 25
    max_watermark_mb: int = 5
    max_uncompressed_mb: int = 200
    max_zip_entries: int = 500
    lo_timeout_s: int = 60
    check_pages: bool = True  # run LibreOffice for the "opens" check and page counts

    font_min_pt: float = 11.0
    margin_min_in: float = 0.5
    page_reduction_target: float = 0.30

    jobs_dir: Path = Path("./var/jobs")
    rulebooks_dir: Path = Path("./rulebooks")
    skin_path: Path = Path("./skin/template.docx")

    week_min: int = 1
    week_max: int = 52
    levels: tuple[str, ...] = ("K", "A", "B", "C", "D")
    # Suggested first on the form; any subject can be typed (see app/subjects.py).
    subjects: tuple[str, ...] = ("ELA",)


settings = Settings()
