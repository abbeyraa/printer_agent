import os
import threading
import time
from datetime import datetime
from typing import Dict, Optional

import agent.config as cfg
import agent.state as st
from agent.runtime import is_port_open, run_service, service_urls, validate_port

try:
    import msvcrt
except ImportError:
    msvcrt = None


def safe_input(prompt: str, default: str = "") -> str:
    try:
        return input(prompt)
    except EOFError:
        return default


def read_key_nonblocking() -> Optional[str]:
    if msvcrt is None:
        return None
    if not msvcrt.kbhit():
        return None

    raw_key = msvcrt.getwch()
    if raw_key in {"\x00", "\xe0"}:
        if msvcrt.kbhit():
            msvcrt.getwch()
        return None
    return raw_key


def clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def print_banner() -> None:
    bind_text = f"{cfg.HOST}:{cfg.PORT}"
    print()
    print("+--------------------------------------------------+")
    print("|                LOCAL PRINT AGENT                 |")
    print("+--------------------------------------------------+")
    print(f"| Primary : {cfg.PRIMARY_PRINTER_NAME[:39]:<39}|")
    print(f"| Backup  : {(cfg.SECONDARY_PRINTER_NAME or '-')[:39]:<39}|")
    print(f"| Bind    : {bind_text[:39]:<39}|")
    print(f"| Auth    : {'enabled' if cfg.API_KEY else 'disabled':<39}|")
    print("+--------------------------------------------------+")


def render_cli_screen() -> None:
    counts = st.count_jobs_by_status()
    backlog_warning = st.queue_backlog_warning_value(counts["queued"])
    with st.jobs_lock:
        queued_jobs = [
            st.jobs[job_id]
            for job_id in st.queued_job_ids
            if job_id in st.jobs and st.jobs[job_id].status == "queued"
        ][:5]
        recent_jobs = sorted(st.jobs.values(), key=lambda item: item.updated_at, reverse=True)[:5]

    clear_screen()
    print_banner()
    print(f"Service : {'RUNNING' if st.service_started else 'STOPPED'}")
    queue_line = f"Queue   : {counts['queued']} queued, {counts['printing']} printing"
    if backlog_warning:
        queue_line += f"  WARNING backlog>={cfg.QUEUE_WARN_THRESHOLD}"
    print(queue_line)
    print(f"History : {counts['success']} success, {counts['failed']} failed, {counts['uncertain']} uncertain")
    if st.recovered_pending_jobs:
        print(f"Recover : resumed {st.recovered_pending_jobs} pending jobs after restart")
    if st.is_primary_degraded():
        print(f"Route   : primary degraded, using backup until {st.primary_degraded_until or '-'}")
    if st.consecutive_failures:
        print(f"Errors  : consecutive_failures={st.consecutive_failures} last_error={st.last_error or '-'}")
    if not st.state_file_ok:
        print(f"State   : ERROR {st.state_file_error}")
    print(f"Updated : {datetime.now().strftime('%H:%M:%S')}")
    print("URLs    :")
    for url in service_urls():
        print(f"  - {url}")

    print()
    print("+-------------------- QUEUE -----------------------+")
    if not queued_jobs:
        print("No queued jobs.")
    else:
        for index, job in enumerate(queued_jobs, start=1):
            summary = job.summary or job.job_id[:12]
            source = f" [{job.project_name or job.source}]" if (job.project_name or job.source) else ""
            print(f"{index:>2}. {(summary + source)[:48]:<48} copies={job.copies:<2}  {job.created_at}")

    print()
    print("+---------------- RECENT JOBS ---------------------+")
    if not recent_jobs:
        print("No jobs yet.")
    else:
        for job in recent_jobs:
            error = f" error={job.error[:36]}" if job.error else ""
            owner = job.project_name or job.source
            owner_text = f" [{owner}]" if owner else ""
            summary = (job.summary or job.job_id[:12]) + owner_text
            print(f"{job.updated_at}  {summary[:40]:<40} {job.status:<8} copies={job.copies}{error}")

    print()
    print("[1] Start service   [2] Setting IP / Port   [3] Full queue")
    print("[4] Refresh now     [5] Show URLs           [0] Exit")
    print(f"Message: {st.cli_message}")
    print("Input action number anytime. Screen auto-refreshes every 1 second.")


def start_service_from_cli() -> None:
    if st.service_started:
        st.cli_message = "Service is already running."
        return

    cfg.load_runtime_config()
    if is_port_open(cfg.HOST, cfg.PORT):
        st.cli_message = f"Port {cfg.PORT} is already in use on {cfg.HOST}. Change the port first."
        return

    st.service_thread = threading.Thread(target=run_service, name="print-agent-http", daemon=True)
    st.service_thread.start()
    st.service_started = True
    st.cli_message = f"Service started on {cfg.HOST}:{cfg.PORT}."


def configure_bind_from_cli() -> None:
    clear_screen()
    print()
    print("Current bind setting")
    print(f"Host: {cfg.HOST}")
    print(f"Port: {cfg.PORT}")
    print()

    new_host = safe_input("New host [blank = keep current]: ").strip()
    new_port_raw = safe_input("New port [blank = keep current]: ").strip()

    updates: Dict[str, str] = {}
    if new_host:
        updates["PRINT_AGENT_HOST"] = new_host

    if new_port_raw:
        new_port = validate_port(new_port_raw)
        if new_port is None:
            st.cli_message = "Invalid port. Use a number from 1 to 65535."
            return
        updates["PRINT_AGENT_PORT"] = str(new_port)

    if not updates:
        st.cli_message = "No changes saved."
        return

    cfg.save_env_values(updates)
    cfg.load_runtime_config()
    st.cli_message = f"Saved bind setting: {cfg.HOST}:{cfg.PORT}"
    if st.service_started:
        st.cli_message += ". Running service keeps old bind until restart."


def print_queue_from_cli() -> None:
    clear_screen()
    with st.jobs_lock:
        queued_jobs = [
            st.jobs[job_id]
            for job_id in st.queued_job_ids
            if job_id in st.jobs and st.jobs[job_id].status == "queued"
        ]
        recent_jobs = sorted(st.jobs.values(), key=lambda item: item.updated_at, reverse=True)[:10]

    print()
    print("+-------------------- QUEUE -----------------------+")
    if not queued_jobs:
        print("No queued jobs.")
    else:
        for index, job in enumerate(queued_jobs, start=1):
            summary = job.summary or job.job_id[:12]
            owner = job.project_name or job.source
            owner_text = f" [{owner}]" if owner else ""
            print(f"{index:>2}. {(summary + owner_text)[:48]:<48} copies={job.copies:<2}  created={job.created_at}")

    print()
    print("+---------------- RECENT JOBS ---------------------+")
    if not recent_jobs:
        print("No jobs yet.")
        return

    for job in recent_jobs:
        error = f"  error={job.error}" if job.error else ""
        owner = job.project_name or job.source
        owner_text = f" [{owner}]" if owner else ""
        summary = (job.summary or job.job_id[:12]) + owner_text
        print(f"{job.updated_at}  {summary[:40]:<40} {job.status:<8} copies={job.copies}{error}")

    safe_input("\nPress Enter to return to live dashboard...")


def run_cli_menu() -> None:
    if msvcrt is None:
        print("Live CLI requires Windows console input. Falling back to direct service mode.")
        run_service()
        return

    refresh_interval = 1.0
    next_refresh = 0.0

    while True:
        now = time.monotonic()
        if now >= next_refresh:
            render_cli_screen()
            next_refresh = now + refresh_interval

        choice = read_key_nonblocking()
        if choice is None:
            time.sleep(0.08)
            continue

        choice = choice.lower().strip()
        if choice == "1":
            start_service_from_cli()
        elif choice == "2":
            configure_bind_from_cli()
            next_refresh = 0.0
        elif choice == "3":
            print_queue_from_cli()
            next_refresh = 0.0
        elif choice in {"4", "r"}:
            st.cli_message = "Manual refresh."
            next_refresh = 0.0
        elif choice == "5":
            st.cli_message = "URLs: " + ", ".join(service_urls())
        elif choice == "0":
            clear_screen()
            print("Exiting print agent CLI.")
            return
        else:
            st.cli_message = "Unknown option."

        next_refresh = 0.0
