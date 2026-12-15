import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

RUNTIME = ROOT / "runtime"
LANDING = RUNTIME / "landing"
QUARANTINE = RUNTIME / "quarantine"
QUEUE = RUNTIME / "queue"
CONFIG_REPO = RUNTIME / "config-repo"
PORTAL_DB = RUNTIME / "portal.db"
WAREHOUSE_DB = RUNTIME / "warehouse.duckdb"
NAVALINK_DB = RUNTIME / "navalink.db"
TEMPLATES = ROOT / "templates"

MOCK_API = os.getenv("MOCK_API_URL", "http://localhost:8000")
PR_MODE = os.getenv("PR_MODE", "local")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_REPO = os.getenv("GITHUB_REPO", "")
MAX_TOPICS_PER_CONNECTOR = int(os.getenv("MAX_TOPICS_PER_CONNECTOR", "20"))

for p in (RUNTIME, LANDING, QUARANTINE, QUEUE):
    p.mkdir(parents=True, exist_ok=True)
