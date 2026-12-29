import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("FINMGR_DATA_DIR", ROOT / "data"))
DB_PATH = DATA_DIR / "finance.db"
INBOX_DIR = DATA_DIR / "inbox"
ARCHIVE_DIR = DATA_DIR / "archive"
FAILED_DIR = DATA_DIR / "failed"
CAS_DIR = DATA_DIR / "cas"
STAGING_DIR = DATA_DIR / "staging"  # files being previewed, not imported yet
# Outside the project folder so resetting that folder can't delete the backups too. A custom data
# folder (tests, a second profile) keeps its own backups and never mixes with the real ones.
BACKUP_DIR = (DATA_DIR / "backups" if "FINMGR_DATA_DIR" in os.environ
              else Path.home() / "Library" / "Application Support" / "Fin Manager" / "Backups")
WEB_DIST = ROOT / "web" / "dist"

for d in (DATA_DIR, INBOX_DIR, ARCHIVE_DIR, FAILED_DIR, CAS_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Defaults for the settings table; editable from the Settings page.
DEFAULT_SETTINGS = {
    "self_names": ["HARDIK JAIN"],
    "employers": ["GEARS OF FUTURE"],
    "llm_enabled": False,  # fully offline by default; Claude is opt-in from Settings
    "llm_model": "claude-opus-5-5",
    "currency": "INR",
    "notify": True,
    "large_txn_threshold": 10000,
}

KEYCHAIN_SERVICE = "fin-manager"
