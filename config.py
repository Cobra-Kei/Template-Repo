from os import getenv
import logging
import re
from logging.handlers import RotatingFileHandler


DEFAULT_API_HASH = '764cb1c8d044fd73dfd61e363594d0ed'
DEFAULT_APP_ID = '29357686'
DEFAULT_BOT_TOKEN = '8991339026:AAHmyu3XIPF-3Z--_X-tBcQA4MG1aSRmxgU'
DEFAULT_OWNER_ID = '1442857853'
DEFAULT_ADMINS = '1442857853'
DEFAULT_ALLOWED_GROUPS = '-1002371406563'
DEFAULT_DB_NAME = 'Cluster0'
DEFAULT_DB_URI = 'mongodb+srv://sk100:sk100@cluster0.yxxaqop.mongodb.net/?retryWrites=true&w=majority'


def _get_str(name: str, default: str = "") -> str:
    return getenv(name, default).strip()


def _get_int(name: str, default: int | str) -> int:
    raw = getenv(name, str(default)).strip()
    return int(raw)



def _get_bool(name: str, default: bool = False) -> bool:
    raw = getenv(name, str(default)).strip().lower()
    return raw in {"1", "true", "yes", "on"}

def _parse_ids(raw: str) -> list[int]:
    ids: list[int] = []
    for part in re.split(r"[\s,]+", (raw or "").strip()):
        if not part:
            continue
        ids.append(int(part))
    return ids


API_HASH = _get_str("API_HASH", DEFAULT_API_HASH)
APP_ID = _get_int("APP_ID", DEFAULT_APP_ID)
BOT_TOKEN = _get_str("BOT_TOKEN", DEFAULT_BOT_TOKEN)
TG_BOT_WORKERS = _get_int("BOT_WORKERS", 20)

# Optional Pyrogram user session string for large Telegram uploads.
# Use a Premium user session if you need uploads above normal bot limits.
USER_SESSION = _get_str("USER_SESSION", "")
LARGE_UPLOAD_THRESHOLD = _get_int("LARGE_UPLOAD_THRESHOLD", 1992294400)

OWNER_ID = _get_int("OWNER_ID", DEFAULT_OWNER_ID)
ADMINS = _parse_ids(_get_str("ADMINS", DEFAULT_ADMINS or str(OWNER_ID)))
if OWNER_ID not in ADMINS:
    ADMINS.append(OWNER_ID)

# Comma/space separated group IDs, example: -1001234567890,-1009876543210.
# Empty means allow all groups. Private use remains restricted to admins.
ALLOWED_GROUPS = _parse_ids(_get_str("ALLOWED_GROUPS", DEFAULT_ALLOWED_GROUPS))

# Render normally injects PORT. Default 10000 keeps Docker web service healthy locally/render-style.
PORT = _get_int("PORT", 10000)

DB_NAME = _get_str("DB_NAME", DEFAULT_DB_NAME) or "Cluster0"
DB_URI = _get_str("DB_URI", DEFAULT_DB_URI)

# Default False prevents FFmpeg/Matroska subtitle codec failures.
# Set PRESERVE_SUBTITLES=true only if your files contain compatible subtitles.
PRESERVE_SUBTITLES = _get_bool("PRESERVE_SUBTITLES", False)

# Runtime workspace. On Render Docker services, mount the persistent disk at
# /app/storage (or set WORK_DIR to your actual disk mount). Keeping FFmpeg
# input/output below this directory prevents large 4K jobs from filling /tmp.
WORK_DIR = _get_str("WORK_DIR", "/app/storage/jobs") or "/app/storage/jobs"
TASK_COOLDOWN_SECONDS = _get_int("TASK_COOLDOWN_SECONDS", 5)
MIN_FREE_DISK_MB = _get_int("MIN_FREE_DISK_MB", 512)
SPLIT_THRESHOLD_BYTES = _get_int("SPLIT_THRESHOLD_BYTES", 1990000000)

LOG_FILE_NAME = "filesharingbot.txt"
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s - %(levelname)s] - %(name)s - %(message)s",
    datefmt="%d-%b-%y %H:%M:%S",
    handlers=[
        RotatingFileHandler(LOG_FILE_NAME, maxBytes=5_000_000, backupCount=2),
        logging.StreamHandler(),
    ],
)
logging.getLogger("pyrogram").setLevel(logging.WARNING)


def LOGGER(name: str) -> logging.Logger:
    return logging.getLogger(name)
