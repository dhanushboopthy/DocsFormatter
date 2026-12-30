"""Settings loaded from environment / .env. See .env.example."""

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

VERSION = "0.2.0"  # of the app: in the validation report, and read by pyproject.toml. Raise it with each release.


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = ""
    ai_mock: bool = True
    ai_timeout_s: float = 60.0

    max_upload_mb: int = 25
    max_watermark_mb: int = 5
    max_batch: int = 30  # packets uploaded together
    max_uncompressed_mb: int = 200
    max_xml_mb: int = 10  # all XML parts together; the client's sample packet has 0.2 MB
    max_zip_entries: int = 500
    check_pages: bool = True  # make PDFs, for the "opens" check, the page counts and the pictures of the pages
    page_maker: Literal["auto", "word", "libreoffice"] = "auto"  # auto: Word where it is installed, else LibreOffice
    libreoffice_path: str = ""  # only if app/page_maker/libreoffice.py does not find it by itself
    lo_timeout_s: int = 60  # per PDF, also for Word
    lo_memory_mb: int = 2048  # per LibreOffice run; 0 = no limit
    workers: int = 2  # packets worked on at once; each runs LibreOffice twice side by side

    font_min_pt: float = 11.0
    margin_min_in: float = 0.5
    page_reduction_target: float = 0.30

    sign_in: bool = True  # False = no accounts, for use on your own computer only
    cookie_secure: bool = True  # False only to sign in over plain http in a browser that insists (Safari)
    history_days: float = 90  # "My packets" keeps names and dates this long; the files go with the job
    # Uploads and results are deleted this long after last use. 0 = keep them: the default on your own
    # computer. The server image sets 24 (see Dockerfile).
    job_ttl_hours: float = 0
    backup_days: int = 0  # keep a backup of each of the last days in var/backups; the server image sets 7
    offsite_backup: bool = False  # deploy/compose.yaml stores them somewhere else too: /healthz then checks that

    jobs_dir: Path = Path("./var/jobs")
    rulebooks_dir: Path = Path("./rulebooks")
    skin_path: Path = Path("./skin/template.docx")

    week_min: int = 1
    week_max: int = 52
    levels: tuple[str, ...] = ("K", "A", "B", "C", "D")
    # Suggested first on the form; any subject can be typed (see app/subjects.py).
    subjects: tuple[str, ...] = ("ELA",)


    @property
    def uses_ai(self) -> bool:
        """Changes that a user writes in the box go to the AI. New layouts never do (app/planner.py)."""
        return not self.ai_mock and bool(self.openrouter_api_key)


settings = Settings()
