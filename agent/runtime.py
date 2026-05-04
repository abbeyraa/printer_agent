import logging
import socket
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import List, Optional

from flask import Flask

import agent.config as cfg
import agent.state as st
from agent.worker import worker_loop


logging_configured_for: Optional[Path] = None


def _resource_path(name: str) -> str:
    return str(Path(__file__).resolve().parent / name)


def create_app() -> Flask:
    cfg.load_runtime_config()
    app = Flask(
        "print_agent",
        template_folder=_resource_path("templates"),
        static_folder=_resource_path("static"),
    )

    from agent.api import register_api_routes
    from agent.web import register_web_routes

    register_web_routes(app)
    register_api_routes(app)
    return app


def configure_logging() -> None:
    global logging_configured_for

    cfg.load_runtime_config()
    target_log_file = Path(cfg.LOG_FILE).resolve()
    if logging_configured_for == target_log_file:
        return

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        cfg.LOG_FILE,
        maxBytes=cfg.LOG_MAX_BYTES,
        backupCount=cfg.LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers.clear()
    root_logger.addHandler(stream_handler)
    root_logger.addHandler(file_handler)
    logging_configured_for = target_log_file


def start_worker_once() -> None:
    if st.worker_started:
        return

    st.worker_started_at = cfg.utc_now()
    worker = threading.Thread(target=worker_loop, name="print-worker", daemon=True)
    worker.start()
    st.worker_started = True


def run_service() -> None:
    configure_logging()
    cfg.load_runtime_config()
    st.load_runtime_state()
    start_worker_once()
    st.service_started = True
    logging.info(
        "starting print agent host=%s port=%s primary_printer=%s secondary_printer=%s failover=%s",
        cfg.HOST,
        cfg.PORT,
        cfg.PRIMARY_PRINTER_NAME,
        cfg.SECONDARY_PRINTER_NAME or "-",
        "on" if st.is_failover_enabled() else "off",
    )
    app = create_app()
    app.run(host=cfg.HOST, port=cfg.PORT, threaded=True, use_reloader=False)


def is_port_open(host: str, port: int) -> bool:
    probe_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    try:
        with socket.create_connection((probe_host, port), timeout=0.4):
            return True
    except OSError:
        return False


def validate_port(value: str) -> Optional[int]:
    try:
        port = int(value)
    except ValueError:
        return None
    if 1 <= port <= 65535:
        return port
    return None


def service_urls() -> List[str]:
    port_suffix = f":{cfg.PORT}"
    urls = [f"http://localhost{port_suffix}"]

    try:
        hostname = socket.gethostname()
        addresses = socket.gethostbyname_ex(hostname)[2]
    except OSError:
        addresses = []

    for address in sorted(set(addresses)):
        if address.startswith("127."):
            continue
        urls.append(f"http://{address}{port_suffix}")

    return urls
