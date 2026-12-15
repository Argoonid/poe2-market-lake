from __future__ import annotations

from pathlib import Path

COMPANION_ROOT = Path(__file__).resolve().parent
REPO_ROOT = COMPANION_ROOT.parent
CONFIG_DIR = REPO_ROOT / "config"
DATA_DIR = REPO_ROOT / "data"
WEB_DIR = COMPANION_ROOT / "web"

OPS_LOG_PATH = CONFIG_DIR / "ops_log.yaml"
COMPANION_DB_PATH = DATA_DIR / "companion.db"
CATALOG_DB_PATH = DATA_DIR / "poe2_catalog.db"