import os
from pathlib import Path
from dataclasses import dataclass, field


@dataclass
class Settings:
    BOT_TOKEN: str = field(default_factory=lambda: os.getenv("BOT_TOKEN", ""))

    BASE_DIR: Path = field(default_factory=lambda: Path(__file__).parent.parent)
    STORAGE_DIR: Path = field(default_factory=lambda: Path(os.getenv("TEMP_DIR", "storage")))

    DATABASE_PATH: str = field(default_factory=lambda: os.getenv("DATABASE_PATH", "storage/bot.db"))

    MAX_WORKERS: int = field(default_factory=lambda: int(os.getenv("MAX_WORKERS", "3")))
    MAX_CONCURRENT_DOWNLOADS: int = field(default_factory=lambda: int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "10")))

    MAX_ACTIVE_JOBS_PER_USER: int = field(default_factory=lambda: int(os.getenv("MAX_ACTIVE_JOBS_PER_USER", "1")))
    MAX_QUEUE_SIZE_PER_USER: int = field(default_factory=lambda: int(os.getenv("MAX_QUEUE_SIZE_PER_USER", "3")))

    MAX_CHAPTER_RANGE: int = field(default_factory=lambda: int(os.getenv("MAX_CHAPTER_RANGE", "50")))

    DOWNLOAD_TIMEOUT: int = field(default_factory=lambda: int(os.getenv("DOWNLOAD_TIMEOUT", "120")))
    REQUEST_TIMEOUT: int = field(default_factory=lambda: int(os.getenv("REQUEST_TIMEOUT", "30")))
    JOB_TIMEOUT: int = field(default_factory=lambda: int(os.getenv("JOB_TIMEOUT", "3600")))

    IMAGE_WIDTH: int = 690
    IMAGE_MAX_HEIGHT: int = 7000
    IMAGE_FORMAT: str = "JPG"
    IMAGE_QUALITY: int = 95

    ADMIN_ID: str = field(default_factory=lambda: os.getenv("ADMIN_ID", ""))

    TELEGRAM_MAX_FILE_SIZE: int = 50 * 1024 * 1024  # 50 MB

    NYXSCANS_BASE_URL: str = "https://nyxscans.com"
    NYXSCANS_API_URL: str = "https://api.nyxscans.com"

    MANGALIB_BASE_URL: str = "https://mangalib.me"
    MANGALIB_API_URL: str = "https://api.cdnlibs.org"
    MANGALIB_SITE_ID: int = 1

    REMANGA_BASE_URL: str = "https://remanga.org"
    REMANGA_API_URL: str = "https://api.remanga.org"

    AZORAFLY_BASE_URL: str = "https://azorafly.com"
    AZORAFLY_API_URL: str = "https://api.azorafly.com"

    CLEANUP_INTERVAL: int = 300
    STALE_JOB_TIMEOUT: int = 3600

    HEADERS: dict = field(default_factory=lambda: {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0.0.0 Safari/537.36"
    })

    CONTAINER_SELECTOR: str = "body > div:nth-of-type(1) > div:nth-of-type(3) > div:nth-of-type(1)"

    def __post_init__(self):
        self.STORAGE_DIR.mkdir(parents=True, exist_ok=True)


settings = Settings()
