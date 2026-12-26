from __future__ import annotations

from pathlib import Path


APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = APP_ROOT / "data"
DB_PATH = DATA_DIR / "题库.db"
STANDARD_IMPORTS_DIR = DATA_DIR / "standard_imports"
STANDARD_STAGING_DIR = DATA_DIR / "standard_staging"
EXPORTS_DIR = DATA_DIR / "exports"
BACKUPS_DIR = DATA_DIR / "backups"
CONFIG_DIR = APP_ROOT / "config"
KNOWLEDGE_CATALOG_PATH = CONFIG_DIR / "knowledge_points.json"
WEB_DIR = APP_ROOT / "web"
APP_VERSION = "1.1.1"


def ensure_directories() -> None:
    for path in (
        DATA_DIR,
        STANDARD_IMPORTS_DIR,
        STANDARD_STAGING_DIR,
        EXPORTS_DIR,
        BACKUPS_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)
