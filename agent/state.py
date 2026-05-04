import json
import logging
import queue
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

import agent.config as cfg
from agent.models import PrintJob, normalize_print_format


job_queue: "queue.Queue[str]" = queue.Queue()
jobs: Dict[str, PrintJob] = {}
queued_job_ids: Deque[str] = deque()
jobs_lock = threading.Lock()

worker_started_at: str = cfg.utc_now()
worker_started: bool = False
service_started: bool = False
service_thread: Optional[threading.Thread] = None
cli_message: str = "Ready."

last_success_at: Optional[str] = None
last_failure_at: Optional[str] = None
last_error: Optional[str] = None
consecutive_failures: int = 0
recovered_pending_jobs: int = 0
state_file_ok: bool = True
state_file_error: str = ""

last_raster_layout: Dict[str, Any] = {}
last_failover_at: Optional[str] = None
last_failover_reason: str = ""
primary_degraded_until: Optional[str] = None
primary_degraded_reason: str = ""
primary_recovery_detail: str = ""


def state_file_path() -> Path:
    return Path(cfg.STATE_FILE)


def mark_state_file_error(message: str) -> None:
    global state_file_ok, state_file_error
    state_file_ok = False
    state_file_error = message


def clear_state_file_error() -> None:
    global state_file_ok, state_file_error
    state_file_ok = True
    state_file_error = ""


def queue_backlog_warning_value(queued_count: int) -> bool:
    return queued_count >= cfg.QUEUE_WARN_THRESHOLD


def normalize_job_summary(value) -> str:
    if not isinstance(value, str):
        return ""
    summary = " ".join(value.strip().split())
    if not summary:
        return ""
    return summary[:120]


def parse_utc_datetime(value) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def is_failover_enabled() -> bool:
    return bool(cfg.SECONDARY_PRINTER_NAME and cfg.SECONDARY_PRINTER_NAME.lower() != cfg.PRIMARY_PRINTER_NAME.lower())


def is_primary_degraded() -> bool:
    if not is_failover_enabled():
        return False
    degraded_until = parse_utc_datetime(primary_degraded_until)
    if degraded_until is None:
        return False
    if datetime.now(timezone.utc) >= degraded_until:
        clear_primary_degraded("primary cooldown expired")
        return False
    from agent.printing import probe_primary_printer_ready  # lazy to avoid circular
    recovery_probe = probe_primary_printer_ready()
    if recovery_probe["ready"]:
        clear_primary_degraded(recovery_probe["detail"])
        return False
    mark_primary_recovery_detail(recovery_probe["detail"])
    return True


def primary_degraded_snapshot() -> Dict[str, Any]:
    degraded = is_primary_degraded()
    return {
        "primary_degraded": degraded,
        "primary_degraded_until": primary_degraded_until,
        "primary_degraded_reason": primary_degraded_reason or None,
        "primary_recovery_detail": primary_recovery_detail or None,
    }


def mark_primary_recovery_detail(detail: str) -> None:
    global primary_recovery_detail
    primary_recovery_detail = detail


def clear_primary_degraded(recovery_detail: str = "") -> None:
    global primary_degraded_until, primary_degraded_reason, primary_recovery_detail
    primary_degraded_until = None
    primary_degraded_reason = ""
    primary_recovery_detail = recovery_detail


def mark_primary_degraded(reason: str) -> None:
    global primary_degraded_until, primary_degraded_reason, primary_recovery_detail
    if cfg.PRIMARY_COOLDOWN_SECONDS <= 0 or not is_failover_enabled():
        return
    primary_degraded_until = datetime.fromtimestamp(
        time.time() + cfg.PRIMARY_COOLDOWN_SECONDS, timezone.utc
    ).isoformat()
    primary_degraded_reason = reason
    primary_recovery_detail = "primary recovery has not been checked yet"


def printer_display_name() -> str:
    if is_failover_enabled():
        return f"{cfg.PRIMARY_PRINTER_NAME} -> {cfg.SECONDARY_PRINTER_NAME}"
    return cfg.PRIMARY_PRINTER_NAME


def append_job_attempt(job: PrintJob, printer_name: str, status: str, error: Optional[str] = None) -> None:
    job.attempts.append(
        {
            "printer_name": printer_name,
            "status": status,
            "error": error or "",
            "timestamp": cfg.utc_now(),
        }
    )


def build_state_payload_locked() -> Dict[str, Any]:
    return {
        "saved_at": cfg.utc_now(),
        "meta": {
            "printer_name": cfg.PRIMARY_PRINTER_NAME,
            "primary_printer_name": cfg.PRIMARY_PRINTER_NAME,
            "secondary_printer_name": cfg.SECONDARY_PRINTER_NAME,
            "host": cfg.HOST,
            "port": cfg.PORT,
            "max_job_history": cfg.MAX_JOB_HISTORY,
            "queue_warn_threshold": cfg.QUEUE_WARN_THRESHOLD,
            "last_success_at": last_success_at,
            "last_failure_at": last_failure_at,
            "last_error": last_error,
            "last_failover_at": last_failover_at,
            "last_failover_reason": last_failover_reason,
            "primary_degraded_until": primary_degraded_until,
            "primary_degraded_reason": primary_degraded_reason,
            "primary_recovery_detail": primary_recovery_detail,
            "consecutive_failures": consecutive_failures,
            "recovered_pending_jobs": recovered_pending_jobs,
        },
        "queued_job_ids": list(queued_job_ids),
        "jobs": [job.public_dict(include_text=True) for job in jobs.values()],
    }


def save_runtime_state() -> None:
    try:
        with jobs_lock:
            payload = build_state_payload_locked()
        target_path = state_file_path()
        temp_path = target_path.with_suffix(target_path.suffix + ".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")
        temp_path.replace(target_path)
        clear_state_file_error()
    except OSError as exc:
        mark_state_file_error(str(exc))
        logging.exception("failed to save runtime state")


def load_runtime_state() -> None:
    global last_success_at, last_failure_at, last_error, last_failover_at, last_failover_reason
    global primary_degraded_until, primary_degraded_reason, primary_recovery_detail
    global consecutive_failures, recovered_pending_jobs

    target_path = state_file_path()
    if not target_path.exists():
        clear_state_file_error()
        return

    try:
        payload = json.loads(target_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        mark_state_file_error(str(exc))
        logging.exception("failed to load runtime state")
        return

    if not isinstance(payload, dict):
        mark_state_file_error("state file root must be an object")
        logging.error("failed to load runtime state: invalid payload root")
        return

    raw_jobs = payload.get("jobs", [])
    raw_queued_job_ids = payload.get("queued_job_ids", [])
    meta = payload.get("meta", {})

    if not isinstance(raw_jobs, list) or not isinstance(raw_queued_job_ids, list) or not isinstance(meta, dict):
        mark_state_file_error("state file payload shape is invalid")
        logging.error("failed to load runtime state: invalid payload shape")
        return

    loaded_jobs: Dict[str, PrintJob] = {}
    recovered_queue: Deque[str] = deque()
    recovered_count = 0

    for raw_job in raw_jobs:
        if not isinstance(raw_job, dict):
            continue
        job_id = str(raw_job.get("job_id", "")).strip()
        text = raw_job.get("text")
        copies = raw_job.get("copies")
        if not job_id or not isinstance(text, str) or not isinstance(copies, int):
            continue
        status = str(raw_job.get("status", "queued")).strip() or "queued"
        summary = normalize_job_summary(raw_job.get("summary"))
        recovery_note = raw_job.get("recovery_note")
        if status == "printing":
            status = "queued"
            recovery_note = "Recovered after agent restart while printing."
        try:
            paper_width_mm = float(raw_job.get("paper_width_mm", 80.0))
        except (TypeError, ValueError):
            paper_width_mm = 80.0
        try:
            paper_height_mm = float(raw_job.get("paper_height_mm", 250.0))
        except (TypeError, ValueError):
            paper_height_mm = 250.0
        job = PrintJob(
            job_id=job_id,
            text=text,
            copies=max(1, copies),
            source=normalize_job_summary(raw_job.get("source")),
            project_name=normalize_job_summary(raw_job.get("project_name")),
            print_format=normalize_print_format(raw_job.get("print_format")),
            image_data_url=raw_job.get("image_data_url") if isinstance(raw_job.get("image_data_url"), str) else "",
            paper_width_mm=max(40.0, min(120.0, paper_width_mm)),
            paper_height_mm=max(20.0, min(1200.0, paper_height_mm)),
            summary=summary,
            status=status,
            created_at=str(raw_job.get("created_at", cfg.utc_now())),
            updated_at=str(raw_job.get("updated_at", cfg.utc_now())),
            error=raw_job.get("error") if isinstance(raw_job.get("error"), str) else None,
            recovery_note=recovery_note if isinstance(recovery_note, str) else None,
            target_printer=cfg.normalize_printer_name(raw_job.get("target_printer")),
            used_fallback=raw_job.get("used_fallback") is True,
            verification_state=str(raw_job.get("verification_state", "")) if raw_job.get("verification_state") is not None else "",
            verification_detail=raw_job.get("verification_detail") if isinstance(raw_job.get("verification_detail"), str) else None,
            attempts=raw_job.get("attempts") if isinstance(raw_job.get("attempts"), list) else [],
        )
        loaded_jobs[job_id] = job

    queue_source = raw_queued_job_ids or [
        job.job_id for job in loaded_jobs.values() if job.status == "queued"
    ]

    for job_id in queue_source:
        job_key = str(job_id).strip()
        job = loaded_jobs.get(job_key)
        if not job:
            continue
        if job.status == "queued":
            recovered_queue.append(job_key)
            recovered_count += 1

    with jobs_lock:
        jobs.clear()
        jobs.update(loaded_jobs)
        queued_job_ids.clear()
        queued_job_ids.extend(recovered_queue)

    while True:
        try:
            job_queue.get_nowait()
            job_queue.task_done()
        except queue.Empty:
            break

    for job_id in list(recovered_queue):
        job_queue.put(job_id)

    last_success_at = meta.get("last_success_at") if isinstance(meta.get("last_success_at"), str) else None
    last_failure_at = meta.get("last_failure_at") if isinstance(meta.get("last_failure_at"), str) else None
    last_error = meta.get("last_error") if isinstance(meta.get("last_error"), str) else None
    last_failover_at = meta.get("last_failover_at") if isinstance(meta.get("last_failover_at"), str) else None
    last_failover_reason = meta.get("last_failover_reason") if isinstance(meta.get("last_failover_reason"), str) else ""
    loaded_degraded_until = meta.get("primary_degraded_until") if isinstance(meta.get("primary_degraded_until"), str) else None
    primary_degraded_until = loaded_degraded_until if parse_utc_datetime(loaded_degraded_until) else None
    primary_degraded_reason = meta.get("primary_degraded_reason") if isinstance(meta.get("primary_degraded_reason"), str) else ""
    primary_recovery_detail = meta.get("primary_recovery_detail") if isinstance(meta.get("primary_recovery_detail"), str) else ""
    try:
        consecutive_failures = int(meta.get("consecutive_failures", 0) or 0)
    except (TypeError, ValueError):
        consecutive_failures = 0
    recovered_pending_jobs = recovered_count

    clear_state_file_error()
    if loaded_jobs:
        save_runtime_state()
    if recovered_count:
        logging.info("recovered %s pending print jobs from state file", recovered_count)


def update_job(job_id: str, status: str, error: Optional[str] = None) -> None:
    global last_success_at, last_failure_at, last_error, consecutive_failures

    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return
        job.status = status
        job.updated_at = cfg.utc_now()
        job.error = error
        if error:
            last_error = error
        if status == "success":
            last_success_at = job.updated_at
            last_error = None
            consecutive_failures = 0
        elif status in {"failed", "uncertain"}:
            last_failure_at = job.updated_at
            consecutive_failures += 1
        if status != "queued":
            try:
                queued_job_ids.remove(job_id)
            except ValueError:
                pass
        trim_job_history_locked()

    save_runtime_state()
    logging.info("job_id=%s status=%s error=%s", job_id, status, error or "")


def trim_job_history_locked() -> None:
    if len(jobs) <= cfg.MAX_JOB_HISTORY:
        return
    removable = [
        job for job in jobs.values()
        if job.status in {"success", "failed", "uncertain"}
    ]
    removable.sort(key=lambda item: item.updated_at)
    for job in removable[: max(0, len(jobs) - cfg.MAX_JOB_HISTORY)]:
        jobs.pop(job.job_id, None)


def wait_for_job_terminal(job_id: str, timeout_seconds: float) -> Optional[PrintJob]:
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while time.monotonic() < deadline:
        with jobs_lock:
            job = jobs.get(job_id)
            if job and job.status in {"success", "failed", "uncertain"}:
                return job
        time.sleep(0.1)
    with jobs_lock:
        job = jobs.get(job_id)
        if job and job.status in {"success", "failed", "uncertain"}:
            return job
    return None


def count_jobs_by_status() -> Dict[str, int]:
    with jobs_lock:
        return {
            "queued": sum(1 for job in jobs.values() if job.status == "queued"),
            "printing": sum(1 for job in jobs.values() if job.status == "printing"),
            "success": sum(1 for job in jobs.values() if job.status == "success"),
            "failed": sum(1 for job in jobs.values() if job.status == "failed"),
            "uncertain": sum(1 for job in jobs.values() if job.status == "uncertain"),
        }
