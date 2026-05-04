import logging
from typing import Optional

import agent.config as cfg
import agent.state as st
from agent.models import PrintJobError
from agent.printing import (
    classify_print_error,
    send_job_to_printer_with_retry,
    cancel_spooler_job,
    spooler_cancel_attempt_status,
)


def print_job(job) -> str:
    route_to_secondary = st.is_primary_degraded()

    for copy_number in range(1, job.copies + 1):
        document_label = job.summary or job.job_id
        document_name = f"Print Agent {document_label} copy {copy_number}"

        if route_to_secondary:
            if not st.is_failover_enabled():
                route_to_secondary = False
            else:
                try:
                    verification = send_job_to_printer_with_retry(job, cfg.SECONDARY_PRINTER_NAME, document_name + " fallback")
                    st.append_job_attempt(job, cfg.SECONDARY_PRINTER_NAME, "success")
                    job.target_printer = cfg.SECONDARY_PRINTER_NAME
                    job.used_fallback = True
                    job.verification_state = verification.get("verification_state", "confirmed")
                    job.verification_detail = verification.get("verification_detail")
                    continue
                except Exception as secondary_error:
                    secondary_info = classify_print_error(secondary_error)
                    st.append_job_attempt(job, cfg.SECONDARY_PRINTER_NAME, secondary_info["status"], str(secondary_error))
                    raise PrintJobError(
                        f"primary skipped because degraded: {cfg.PRIMARY_PRINTER_NAME}: {st.primary_degraded_reason or 'cooldown active'}; "
                        f"fallback failed: {cfg.SECONDARY_PRINTER_NAME}: {secondary_error}",
                        secondary_info["status"],
                        False,
                    ) from secondary_error

        try:
            verification = send_job_to_printer_with_retry(job, cfg.PRIMARY_PRINTER_NAME, document_name)
            st.append_job_attempt(job, cfg.PRIMARY_PRINTER_NAME, "success")
            job.target_printer = cfg.PRIMARY_PRINTER_NAME
            job.verification_state = verification.get("verification_state", "confirmed")
            job.verification_detail = verification.get("verification_detail")
            st.clear_primary_degraded()
        except Exception as primary_error:
            primary_info = classify_print_error(primary_error)
            primary_status = primary_info["status"]
            allow_failover = primary_info["allow_failover"]
            primary_spooler_job_id = primary_info["spooler_job_id"]
            st.append_job_attempt(job, cfg.PRIMARY_PRINTER_NAME, primary_status, str(primary_error))
            job.verification_state = "uncertain" if primary_status == "uncertain" else "failed"
            job.verification_detail = str(primary_error)
            should_failover = st.is_failover_enabled() and (allow_failover or (primary_status == "uncertain" and cfg.FAILOVER_ON_UNCERTAIN))
            if not should_failover:
                raise

            cancel_result = cancel_spooler_job(cfg.PRIMARY_PRINTER_NAME, primary_spooler_job_id)
            st.append_job_attempt(job, cfg.PRIMARY_PRINTER_NAME, spooler_cancel_attempt_status(cancel_result["status"]), cancel_result["detail"])
            if not cancel_result["ok"] and cfg.BLOCK_FALLBACK_IF_CANCEL_UNCONFIRMED:
                job.verification_detail = cancel_result["detail"]
                raise PrintJobError(
                    f"primary failed: {cfg.PRIMARY_PRINTER_NAME}: {primary_error}; "
                    f"fallback blocked because primary spooler cleanup is not confirmed: {cancel_result['detail']}",
                    primary_status,
                    False,
                    primary_spooler_job_id,
                ) from primary_error

            st.last_failover_at = cfg.utc_now()
            st.last_failover_reason = str(primary_error)
            st.mark_primary_degraded(str(primary_error))
            route_to_secondary = True
            logging.warning(
                "job_id=%s primary printer failed printer=%s fallback=%s status=%s error=%s",
                job.job_id, cfg.PRIMARY_PRINTER_NAME, cfg.SECONDARY_PRINTER_NAME, primary_status, primary_error,
            )
            try:
                verification = send_job_to_printer_with_retry(job, cfg.SECONDARY_PRINTER_NAME, document_name + " fallback")
                st.append_job_attempt(job, cfg.SECONDARY_PRINTER_NAME, "success")
                job.target_printer = cfg.SECONDARY_PRINTER_NAME
                job.used_fallback = True
                job.verification_state = verification.get("verification_state", "confirmed")
                job.verification_detail = verification.get("verification_detail")
            except Exception as secondary_error:
                secondary_info = classify_print_error(secondary_error)
                secondary_status = secondary_info["status"]
                st.append_job_attempt(job, cfg.SECONDARY_PRINTER_NAME, secondary_status, str(secondary_error))
                raise PrintJobError(
                    f"primary failed: {cfg.PRIMARY_PRINTER_NAME}: {primary_error}; "
                    f"fallback failed: {cfg.SECONDARY_PRINTER_NAME}: {secondary_error}",
                    secondary_status,
                    False,
                ) from secondary_error

    return "success"


def worker_loop() -> None:
    logging.info(
        "print worker started primary_printer=%s secondary_printer=%s failover=%s",
        cfg.PRIMARY_PRINTER_NAME,
        cfg.SECONDARY_PRINTER_NAME or "-",
        "on" if st.is_failover_enabled() else "off",
    )
    while True:
        job_id = st.job_queue.get()
        try:
            with st.jobs_lock:
                job = st.jobs.get(job_id)

            if not job:
                logging.warning("job_id=%s missing from registry", job_id)
                continue

            st.update_job(job_id, "printing")
            terminal_status = print_job(job)
            st.update_job(job_id, terminal_status)
        except Exception as exc:
            terminal_status = exc.terminal_status if isinstance(exc, PrintJobError) else "failed"
            st.update_job(job_id, terminal_status, str(exc))
            logging.exception("job_id=%s failed", job_id)
        finally:
            st.job_queue.task_done()
