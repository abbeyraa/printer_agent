import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from dotenv import load_dotenv


ENV_PATH = Path(".env")

HOST = "0.0.0.0"
PORT = 5000
PRIMARY_PRINTER_NAME = "POS-80"
SECONDARY_PRINTER_NAME = ""
LOG_FILE = "print_agent.log"
API_KEY = ""
STATE_FILE = "print_agent_state.json"

ENCODING = "cp437"
FEED_LINES = 4
ENABLE_CUT = True
MAX_COPIES = 10
MAX_JOB_HISTORY = 500
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5
QUEUE_WARN_THRESHOLD = 50
VERIFY_TIMEOUT_SECONDS = 10.0
VERIFY_POLL_INTERVAL_SECONDS = 0.25
VERIFY_AFTER_SUBMIT = False
FAILOVER_ON_UNCERTAIN = True
PRIMARY_COOLDOWN_SECONDS = 60.0
PRINT_RETRY_ATTEMPTS = 1
PRINT_RETRY_DELAY_SECONDS = 0.5
CANCEL_PRIMARY_BEFORE_FALLBACK = True
BLOCK_FALLBACK_IF_CANCEL_UNCONFIRMED = True
SPOOLER_CANCEL_TIMEOUT_SECONDS = 4.0
SPOOLER_CANCEL_POLL_INTERVAL_SECONDS = 0.25
RASTER_SHIFT_X_MM = 0.0
RASTER_SIDE_MARGIN_MM = 2.0


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def env_int(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default))
    try:
        return int(raw_value)
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    raw_value = os.getenv(name, str(default))
    try:
        return float(raw_value)
    except ValueError:
        return default


def env_bool(name: str, default: bool) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


def normalize_printer_name(value) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def load_runtime_config() -> None:
    global HOST, PORT, PRIMARY_PRINTER_NAME, SECONDARY_PRINTER_NAME, LOG_FILE, API_KEY, STATE_FILE
    global ENCODING, FEED_LINES, ENABLE_CUT, MAX_COPIES, MAX_JOB_HISTORY
    global LOG_MAX_BYTES, LOG_BACKUP_COUNT, QUEUE_WARN_THRESHOLD
    global VERIFY_TIMEOUT_SECONDS, VERIFY_POLL_INTERVAL_SECONDS, VERIFY_AFTER_SUBMIT
    global FAILOVER_ON_UNCERTAIN, PRIMARY_COOLDOWN_SECONDS, PRINT_RETRY_ATTEMPTS, PRINT_RETRY_DELAY_SECONDS
    global CANCEL_PRIMARY_BEFORE_FALLBACK, BLOCK_FALLBACK_IF_CANCEL_UNCONFIRMED
    global SPOOLER_CANCEL_TIMEOUT_SECONDS, SPOOLER_CANCEL_POLL_INTERVAL_SECONDS
    global RASTER_SHIFT_X_MM, RASTER_SIDE_MARGIN_MM

    load_dotenv(ENV_PATH, override=False)

    HOST = os.getenv("PRINT_AGENT_HOST", "0.0.0.0").strip() or "0.0.0.0"
    PORT = env_int("PRINT_AGENT_PORT", 5000)
    legacy_printer_name = normalize_printer_name(os.getenv("PRINT_AGENT_PRINTER", ""))
    PRIMARY_PRINTER_NAME = normalize_printer_name(os.getenv("PRINT_AGENT_PRIMARY_PRINTER", "")) or legacy_printer_name or "POS-80"
    SECONDARY_PRINTER_NAME = normalize_printer_name(os.getenv("PRINT_AGENT_SECONDARY_PRINTER", ""))
    LOG_FILE = os.getenv("PRINT_AGENT_LOG", "print_agent.log").strip() or "print_agent.log"
    API_KEY = os.getenv("PRINT_AGENT_API_KEY", "")
    STATE_FILE = os.getenv("PRINT_AGENT_STATE_FILE", "print_agent_state.json").strip() or "print_agent_state.json"

    ENCODING = os.getenv("PRINT_AGENT_ENCODING", "cp437").strip() or "cp437"
    FEED_LINES = env_int("PRINT_AGENT_FEED_LINES", 4)
    ENABLE_CUT = os.getenv("PRINT_AGENT_CUT", "1") == "1"
    MAX_COPIES = env_int("PRINT_AGENT_MAX_COPIES", 10)
    MAX_JOB_HISTORY = env_int("PRINT_AGENT_MAX_JOB_HISTORY", 500)
    LOG_MAX_BYTES = max(1024, env_int("PRINT_AGENT_LOG_MAX_BYTES", 5 * 1024 * 1024))
    LOG_BACKUP_COUNT = max(1, env_int("PRINT_AGENT_LOG_BACKUP_COUNT", 5))
    QUEUE_WARN_THRESHOLD = max(1, env_int("PRINT_AGENT_QUEUE_WARN_THRESHOLD", 50))
    VERIFY_TIMEOUT_SECONDS = max(1.0, env_float("PRINT_AGENT_VERIFY_TIMEOUT_SECONDS", 10.0))
    VERIFY_POLL_INTERVAL_SECONDS = max(0.1, env_float("PRINT_AGENT_VERIFY_POLL_INTERVAL_SECONDS", 0.25))
    VERIFY_AFTER_SUBMIT = env_bool("PRINT_AGENT_VERIFY_AFTER_SUBMIT", False)
    FAILOVER_ON_UNCERTAIN = env_bool("PRINT_AGENT_FAILOVER_ON_UNCERTAIN", True)
    PRIMARY_COOLDOWN_SECONDS = max(0.0, env_float("PRINT_AGENT_PRIMARY_COOLDOWN_SECONDS", 60.0))
    PRINT_RETRY_ATTEMPTS = max(0, env_int("PRINT_AGENT_PRINT_RETRY_ATTEMPTS", 1))
    PRINT_RETRY_DELAY_SECONDS = max(0.0, env_float("PRINT_AGENT_PRINT_RETRY_DELAY_SECONDS", 0.5))
    CANCEL_PRIMARY_BEFORE_FALLBACK = env_bool("PRINT_AGENT_CANCEL_PRIMARY_BEFORE_FALLBACK", True)
    BLOCK_FALLBACK_IF_CANCEL_UNCONFIRMED = env_bool("PRINT_AGENT_BLOCK_FALLBACK_IF_CANCEL_UNCONFIRMED", True)
    SPOOLER_CANCEL_TIMEOUT_SECONDS = max(0.5, env_float("PRINT_AGENT_SPOOLER_CANCEL_TIMEOUT_SECONDS", 4.0))
    SPOOLER_CANCEL_POLL_INTERVAL_SECONDS = max(0.1, env_float("PRINT_AGENT_SPOOLER_CANCEL_POLL_INTERVAL_SECONDS", 0.25))
    RASTER_SHIFT_X_MM = max(-10.0, min(10.0, env_float("PRINT_AGENT_RASTER_SHIFT_X_MM", 0.0)))
    RASTER_SIDE_MARGIN_MM = max(0.0, min(8.0, env_float("PRINT_AGENT_RASTER_SIDE_MARGIN_MM", 2.0)))


def save_env_values(updates: Dict[str, str]) -> None:
    lines: List[str] = []
    seen = set()

    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()

    updated_lines: List[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            updated_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            updated_lines.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            updated_lines.append(line)

    for key, value in updates.items():
        if key not in seen:
            updated_lines.append(f"{key}={value}")

    ENV_PATH.write_text("\n".join(updated_lines).rstrip() + "\n", encoding="utf-8")
    for key, value in updates.items():
        os.environ[key] = value
