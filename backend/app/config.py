"""Central settings. Override any value with an environment variable or backend/.env."""
from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_file = BACKEND_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

DATA_DIR = Path(os.getenv("IELTS_DATA_DIR", BACKEND_DIR / "data"))
DEBUG_DIR = DATA_DIR / "debug"              # screenshots + HTML of unexpected pages
LOCATIONS_FILE = DATA_DIR / "locations.json"  # cached countries / cities
SECRET_KEY_FILE = DATA_DIR / "secret.key"      # Fernet key: encrypts account password + personal details
DB_URL = os.getenv("IELTS_DB_URL", f"sqlite:///{DATA_DIR / 'ielts.db'}")

# Dedicated Chrome profile: cookies + bot-manager state persist between runs (looks like a returning visitor).
# The site's bot protection blocks a PROFILE (its cookies/session), not your IP. On a block the scraper
# switches to the next profile: <PROFILES_ROOT>/profile-1 ... profile-<PROFILE_COUNT>, then back to 1.
PROFILES_ROOT = Path(os.getenv("PROFILES_ROOT", Path.home() / ".ielts-chrome")).expanduser()
PROFILE_COUNT = int(os.getenv("PROFILE_COUNT", "5"))
ROTATE_ON_BLOCK = os.getenv("ROTATE_ON_BLOCK", "1") == "1"
ROTATE_PAUSE_MIN = int(os.getenv("ROTATE_PAUSE_MIN", "3"))   # short pause after switching profile
# If the profile just switched to is blocked before ONE good check, the block is not about the profile
# (IP / pace): then no further switch, the normal long pause applies.
STATE_FILE_NAME = "state.json"
# Kept for a fixed single profile (set it to disable rotation's folder naming).
CHROME_PROFILE_DIR = Path(os.getenv("CHROME_PROFILE_DIR", PROFILES_ROOT / "profile-1")).expanduser()
HEADLESS = os.getenv("HEADLESS", "0") == "1"   # keep 0: a visible Chrome is far less likely to be flagged
PAGE_TIMEOUT = int(os.getenv("PAGE_TIMEOUT", "40"))

# Scheduling (seconds unless stated)
DEFAULT_INTERVAL_S = int(os.getenv("DEFAULT_INTERVAL_S", "60"))
MIN_INTERVAL_S = int(os.getenv("MIN_INTERVAL_S", "45"))
# All searches together: with 2+ searches they share this budget (2 searches -> each ~every 90 s).
# 20 s got the scraper blocked after ~13 checks in 6 min (2026-12-18).
MIN_GAP_BETWEEN_CHECKS = int(os.getenv("MIN_GAP_BETWEEN_CHECKS", "45"))
JITTER = (float(os.getenv("JITTER_MIN", "0.85")), float(os.getenv("JITTER_MAX", "1.3")))  # x interval
# Same dates as the previous check -> slow down: 5 min, then +1 min per check with the same dates
# (6, 7, 8 … up to SAME_DATES_MAX_MIN). Any change (new / removed dates) -> back to the normal interval.
SAME_DATES_FIRST_MIN = int(os.getenv("SAME_DATES_FIRST_MIN", "5"))
SAME_DATES_STEP_MIN = int(os.getenv("SAME_DATES_STEP_MIN", "1"))
SAME_DATES_MAX_MIN = int(os.getenv("SAME_DATES_MAX_MIN", "15"))
BLOCK_PAUSE_MIN = int(os.getenv("BLOCK_PAUSE_MIN", "20"))          # 1st block; doubles each block in a row
MAX_BLOCK_PAUSE_MIN = int(os.getenv("MAX_BLOCK_PAUSE_MIN", "180"))  # 20 -> 40 -> 80 -> 160 -> 180
ERRORS_BEFORE_RESTART = int(os.getenv("ERRORS_BEFORE_RESTART", "3"))  # restart Chrome after N errors in a row
IDLE_CLOSE_BROWSER_MIN = int(os.getenv("IDLE_CLOSE_BROWSER_MIN", "10"))
DESKTOP_NOTIFY = os.getenv("DESKTOP_NOTIFY", "1") == "1"           # desktop popup on new dates

# Auto-book
BOOKING_MAX_STEPS = int(os.getenv("BOOKING_MAX_STEPS", "14"))   # pages the booker walks through at most
BOOKING_STEP_TIMEOUT = int(os.getenv("BOOKING_STEP_TIMEOUT", "25"))

CORS_ORIGINS = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")

for d in (DATA_DIR, DEBUG_DIR):
    d.mkdir(parents=True, exist_ok=True)
