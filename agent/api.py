import logging
import uuid
from typing import Any, Dict, Optional

from flask import Flask, jsonify, make_response, request

import agent.config as cfg
import agent.state as st
from agent.models import PrintJob, normalize_print_format
from agent.printing import get_print_capabilities, list_installed_printers


def register_api_routes(app: Flask) -> None:
    def auth_required() -> Optional[Any]:
        if not cfg.API_KEY:
            return None
        supplied_key = request.headers.get("X-API-Key", "")
        if supplied_key != cfg.API_KEY:
            return jsonify({"error": "unauthorized"}), 401
        return None

    def preflight_response() -> Any:
        return make_response(("", 204))

    def runtime_payload() -> Dict[str, Any]:
        return {
            "host": cfg.HOST,
            "port": cfg.PORT,
            "api_key_enabled": bool(cfg.API_KEY),
            "api_key_value": cfg.API_KEY,
            "primary_printer_name": cfg.PRIMARY_PRINTER_NAME,
            "secondary_printer_name": cfg.SECONDARY_PRINTER_NAME,
            "printer_name": st.printer_display_name(),
            "max_copies": cfg.MAX_COPIES,
            "cut_enabled": cfg.ENABLE_CUT,
            "feed_lines": cfg.FEED_LINES,
            "queue_backlog_threshold": cfg.QUEUE_WARN_THRESHOLD,
            "state_file": cfg.STATE_FILE,
            "service_started": st.service_started,
        }

    @app.after_request
    def add_cors_headers(response: Any) -> Any:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-API-Key"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        return response

    @app.get("/printers")
    def get_printers() -> Any:
        auth_response = auth_required()
        if auth_response:
            return auth_response

        return jsonify(
            {
                "printers": list_installed_printers(),
                "primary_printer_name": cfg.PRIMARY_PRINTER_NAME,
                "secondary_printer_name": cfg.SECONDARY_PRINTER_NAME,
            }
        )

    @app.route("/config/printers", methods=["POST", "OPTIONS"])
    def save_printer_config() -> Any:
        if request.method == "OPTIONS":
            return preflight_response()

        auth_response = auth_required()
        if auth_response:
            return auth_response

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "request body must be JSON"}), 400

        primary_printer = cfg.normalize_printer_name(payload.get("primary_printer"))
        secondary_printer = cfg.normalize_printer_name(payload.get("secondary_printer"))
        if not primary_printer:
            return jsonify({"error": "primary_printer is required"}), 400
        if secondary_printer and secondary_printer.lower() == primary_printer.lower():
            return jsonify({"error": "secondary_printer must be different from primary_printer"}), 400

        installed_printers = {item["name"].lower() for item in list_installed_printers()}
        if installed_printers and primary_printer.lower() not in installed_printers:
            return jsonify({"error": f"primary_printer not found: {primary_printer}"}), 400
        if installed_printers and secondary_printer and secondary_printer.lower() not in installed_printers:
            return jsonify({"error": f"secondary_printer not found: {secondary_printer}"}), 400

        cfg.save_env_values(
            {
                "PRINT_AGENT_PRIMARY_PRINTER": primary_printer,
                "PRINT_AGENT_SECONDARY_PRINTER": secondary_printer,
                "PRINT_AGENT_PRINTER": primary_printer,
            }
        )
        cfg.load_runtime_config()
        st.clear_primary_degraded()
        st.save_runtime_state()

        return jsonify(
            {
                "ok": True,
                "message": "Printer routing saved. Running jobs use the new routing immediately.",
                "primary_printer_name": cfg.PRIMARY_PRINTER_NAME,
                "secondary_printer_name": cfg.SECONDARY_PRINTER_NAME,
                "failover_enabled": st.is_failover_enabled(),
                **st.primary_degraded_snapshot(),
            }
        )

    @app.route("/config/runtime", methods=["GET", "POST", "OPTIONS"])
    def config_runtime() -> Any:
        if request.method == "OPTIONS":
            return preflight_response()

        auth_response = auth_required()
        if auth_response:
            return auth_response

        if request.method == "GET":
            return jsonify(runtime_payload())

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "request body must be JSON"}), 400

        updates: Dict[str, str] = {}
        errors = []
        restart_required = False

        if "host" in payload:
            host = str(payload.get("host", "")).strip()
            if not host:
                errors.append("host is required")
            else:
                updates["PRINT_AGENT_HOST"] = host
                restart_required = restart_required or host != cfg.HOST

        if "port" in payload:
            try:
                port = int(payload.get("port"))
            except (TypeError, ValueError):
                port = 0
            if port < 1 or port > 65535:
                errors.append("port must be an integer from 1 to 65535")
            else:
                updates["PRINT_AGENT_PORT"] = str(port)
                restart_required = restart_required or port != cfg.PORT

        if "api_key" in payload:
            updates["PRINT_AGENT_API_KEY"] = str(payload.get("api_key") or "").strip()

        if errors:
            return jsonify({"error": "; ".join(errors)}), 400

        if updates:
            cfg.save_env_values(updates)
            cfg.load_runtime_config()
            st.save_runtime_state()

        return jsonify(
            {
                "ok": True,
                "message": "Runtime settings saved.",
                "restart_required": restart_required,
                **runtime_payload(),
            }
        )

    @app.route("/status", methods=["GET", "OPTIONS"])
    def status() -> Any:
        if request.method == "OPTIONS":
            return preflight_response()

        counts = st.count_jobs_by_status()
        backlog_warning = st.queue_backlog_warning_value(counts["queued"])
        capabilities = get_print_capabilities()

        return jsonify(
            {
                "ok": True,
                "printer_name": st.printer_display_name(),
                "primary_printer_name": cfg.PRIMARY_PRINTER_NAME,
                "secondary_printer_name": cfg.SECONDARY_PRINTER_NAME,
                "failover_enabled": st.is_failover_enabled(),
                "host": cfg.HOST,
                "port": cfg.PORT,
                "queue_size": st.job_queue.qsize(),
                "jobs": counts,
                "worker_started_at": st.worker_started_at,
                "timestamp": cfg.utc_now(),
                "auth_enabled": bool(cfg.API_KEY),
                "cut_enabled": cfg.ENABLE_CUT,
                "feed_lines": cfg.FEED_LINES,
                "last_success_at": st.last_success_at,
                "last_failure_at": st.last_failure_at,
                "last_error": st.last_error,
                "last_failover_at": st.last_failover_at,
                "last_failover_reason": st.last_failover_reason or None,
                **st.primary_degraded_snapshot(),
                "verify_after_submit": cfg.VERIFY_AFTER_SUBMIT,
                "failover_on_uncertain": cfg.FAILOVER_ON_UNCERTAIN,
                "cancel_primary_before_fallback": cfg.CANCEL_PRIMARY_BEFORE_FALLBACK,
                "block_fallback_if_cancel_unconfirmed": cfg.BLOCK_FALLBACK_IF_CANCEL_UNCONFIRMED,
                "spooler_cancel_timeout_seconds": cfg.SPOOLER_CANCEL_TIMEOUT_SECONDS,
                "primary_cooldown_seconds": cfg.PRIMARY_COOLDOWN_SECONDS,
                "print_retry_attempts": cfg.PRINT_RETRY_ATTEMPTS,
                "consecutive_failures": st.consecutive_failures,
                "recovered_pending_jobs": st.recovered_pending_jobs,
                "queue_backlog_warning": backlog_warning,
                "queue_backlog_threshold": cfg.QUEUE_WARN_THRESHOLD,
                "state_file_ok": st.state_file_ok,
                "state_file_error": st.state_file_error or None,
                "state_file": cfg.STATE_FILE,
                **capabilities,
            }
        )

    @app.route("/print", methods=["POST", "OPTIONS"])
    def submit_print() -> Any:
        if request.method == "OPTIONS":
            return preflight_response()

        auth_response = auth_required()
        if auth_response:
            return auth_response

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "request body must be JSON"}), 400

        requested_format = payload.get("format", "raw_text")
        print_format = normalize_print_format(requested_format)
        if isinstance(requested_format, str) and requested_format.strip() and print_format != requested_format.strip().lower():
            return jsonify({"error": "format must be raw_text or raster_png"}), 400

        text = ""
        image_data_url = ""
        paper_width_mm = 80.0
        paper_height_mm = 250.0

        if print_format == "raster_png":
            image_data_url = payload.get("image_data_url") or ""
            if not image_data_url and isinstance(payload.get("image_base64"), str) and payload.get("image_base64").strip():
                image_data_url = "data:image/png;base64," + payload.get("image_base64").strip()
            if not isinstance(image_data_url, str) or not image_data_url.strip():
                return jsonify({"error": "image_data_url must be a non-empty PNG data URL"}), 400
            try:
                paper_width_mm = float(payload.get("paper_width_mm", 80))
            except (TypeError, ValueError):
                return jsonify({"error": "paper_width_mm must be numeric"}), 400
            paper_width_mm = max(40.0, min(120.0, paper_width_mm))
            try:
                paper_height_mm = float(payload.get("paper_height_mm", 250))
            except (TypeError, ValueError):
                return jsonify({"error": "paper_height_mm must be numeric"}), 400
            paper_height_mm = max(20.0, min(1200.0, paper_height_mm))
        else:
            text = payload.get("text")
            if not isinstance(text, str) or not text.strip():
                return jsonify({"error": "text must be a non-empty string"}), 400
            text = text.strip()

        copies = payload.get("copies", 1)
        if not isinstance(copies, int):
            return jsonify({"error": "copies must be an integer"}), 400
        if copies < 1 or copies > cfg.MAX_COPIES:
            return jsonify({"error": f"copies must be between 1 and {cfg.MAX_COPIES}"}), 400

        wait_result = payload.get("wait_result") is True
        wait_timeout_ms = payload.get("wait_timeout_ms", 4000)
        try:
            wait_timeout_ms = int(wait_timeout_ms)
        except (TypeError, ValueError):
            wait_timeout_ms = 4000
        wait_timeout_ms = max(500, min(wait_timeout_ms, 15000))

        summary = st.normalize_job_summary(payload.get("summary"))
        source = st.normalize_job_summary(payload.get("source"))
        project_name = st.normalize_job_summary(payload.get("project_name"))
        job_id = uuid.uuid4().hex
        job = PrintJob(
            job_id=job_id,
            text=text,
            copies=copies,
            source=source,
            project_name=project_name,
            print_format=print_format,
            image_data_url=image_data_url,
            paper_width_mm=paper_width_mm,
            paper_height_mm=paper_height_mm,
            summary=summary,
        )

        with st.jobs_lock:
            st.jobs[job_id] = job
            st.queued_job_ids.append(job_id)

        st.job_queue.put(job_id)
        st.save_runtime_state()
        logging.info(
            "job_id=%s status=queued copies=%s source=%s project=%s",
            job_id,
            copies,
            source or "-",
            project_name or "-",
        )

        if wait_result:
            terminal_job = st.wait_for_job_terminal(job_id, wait_timeout_ms / 1000.0)
            if terminal_job:
                response_payload = terminal_job.public_dict()
                response_payload["ok"] = terminal_job.status == "success"
                return jsonify(response_payload), (200 if terminal_job.status == "success" else 409)

        return jsonify({"job_id": job_id, "status": "queued"}), 202

    @app.get("/queue")
    def list_queue() -> Any:
        auth_response = auth_required()
        if auth_response:
            return auth_response

        with st.jobs_lock:
            queued_jobs = [
                st.jobs[job_id].public_dict()
                for job_id in st.queued_job_ids
                if job_id in st.jobs and st.jobs[job_id].status == "queued"
            ]

        return jsonify({"queue": queued_jobs, "queue_size": len(queued_jobs)})

    @app.get("/jobs")
    def list_jobs() -> Any:
        auth_response = auth_required()
        if auth_response:
            return auth_response

        raw_limit = request.args.get("limit", "30")
        try:
            limit = max(1, min(int(raw_limit), 100))
        except ValueError:
            return jsonify({"error": "limit must be an integer"}), 400

        with st.jobs_lock:
            recent_jobs = sorted(st.jobs.values(), key=lambda item: item.updated_at, reverse=True)[:limit]
            data = [job.public_dict() for job in recent_jobs]

        return jsonify({"jobs": data, "count": len(data)})

    @app.get("/job/<job_id>")
    def get_job(job_id: str) -> Any:
        auth_response = auth_required()
        if auth_response:
            return auth_response

        with st.jobs_lock:
            job = st.jobs.get(job_id)
            if not job:
                return jsonify({"error": "job not found"}), 404
            data = job.public_dict(include_text=True)

        return jsonify(data)

    @app.route("/config/calibration", methods=["GET", "POST", "OPTIONS"])
    def calibration() -> Any:
        if request.method == "OPTIONS":
            return preflight_response()

        if request.method == "GET":
            return jsonify(
                {
                    "raster_shift_x_mm": cfg.RASTER_SHIFT_X_MM,
                    "raster_side_margin_mm": cfg.RASTER_SIDE_MARGIN_MM,
                    "last_raster_layout": st.last_raster_layout if st.last_raster_layout else None,
                }
            )

        auth_response = auth_required()
        if auth_response:
            return auth_response

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "request body must be JSON"}), 400

        errors = []
        new_shift = cfg.RASTER_SHIFT_X_MM
        new_margin = cfg.RASTER_SIDE_MARGIN_MM

        if "raster_shift_x_mm" in payload:
            try:
                new_shift = max(-10.0, min(10.0, float(payload["raster_shift_x_mm"])))
            except (TypeError, ValueError):
                errors.append("raster_shift_x_mm must be numeric (-10 to +10)")

        if "raster_side_margin_mm" in payload:
            try:
                new_margin = max(0.0, min(8.0, float(payload["raster_side_margin_mm"])))
            except (TypeError, ValueError):
                errors.append("raster_side_margin_mm must be numeric (0 to 8)")

        if errors:
            return jsonify({"error": "; ".join(errors)}), 400

        cfg.save_env_values(
            {
                "PRINT_AGENT_RASTER_SHIFT_X_MM": str(new_shift),
                "PRINT_AGENT_RASTER_SIDE_MARGIN_MM": str(new_margin),
            }
        )
        cfg.load_runtime_config()

        logging.info("calibration updated shift_x_mm=%.2f side_margin_mm=%.2f", new_shift, new_margin)
        return jsonify(
            {
                "ok": True,
                "raster_shift_x_mm": cfg.RASTER_SHIFT_X_MM,
                "raster_side_margin_mm": cfg.RASTER_SIDE_MARGIN_MM,
            }
        )
