from __future__ import annotations

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_ROOT.parent
CONFIG_DIR = REPO_ROOT / "config"
OPS_LOG_PATH = CONFIG_DIR / "ops_log.yaml"
VIEWS_SQL_PATH = PACKAGE_ROOT / "sql" / "views.sql"
ARCHIVE_ROOT = REPO_ROOT / "archives"