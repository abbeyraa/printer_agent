import base64
import logging
import time
from io import BytesIO
from typing import Any, Dict, List, Optional

import agent.config as cfg
import agent.state as st
from agent.models import PrintJobError

try:
    from PIL import Image, ImageWin
except ImportError:
    Image = None
    ImageWin = None

try:
    import win32print
except ImportError:
    win32print = None

try:
    import win32ui
    import win32con
    import win32gui
except ImportError:
    win32ui = None
    win32con = None
    win32gui = None


ESC = b"\x1b"
GS = b"\x1d"
CMD_INIT = ESC + b"@"
CMD_BOLD_ON = ESC + b"E\x01"
CMD_BOLD_OFF = ESC + b"E\x00"
CMD_ALIGN_LEFT = ESC + b"a\x00"
CMD_ALIGN_CENTER = ESC + b"a\x01"
CMD_ALIGN_RIGHT = ESC + b"a\x02"
CMD_ABSOLUTE_POSITION = ESC + b"$"
CMD_FONT_A = ESC + b"M\x00"
CMD_CODEPAGE_CP437 = ESC + b"t\x00"
CMD_CUT_FULL = GS + b"V\x00"

ALIGN_MARKER_PREFIX = "[[ALIGN:"
ALIGN_MARKER_SUFFIX = "]]"
ALIGN_COMMANDS = {
    "LEFT": CMD_ALIGN_LEFT,
    "CENTER": CMD_ALIGN_CENTER,
    "RIGHT": CMD_ALIGN_RIGHT,
}
RAW_TEXT_COLUMNS = 42
RAW_TEXT_CHAR_WIDTH_DOTS = 12
RAW_TEXT_PAPER_WIDTH_DOTS = 576
RAW_TEXT_BLOCK_WIDTH_DOTS = RAW_TEXT_COLUMNS * RAW_TEXT_CHAR_WIDTH_DOTS
RAW_TEXT_LEFT_GUTTER_DOTS = max(0, (RAW_TEXT_PAPER_WIDTH_DOTS - RAW_TEXT_BLOCK_WIDTH_DOTS) // 2)


def parse_aligned_text_line(raw_line: str) -> tuple[str, str]:
    line = str(raw_line or "")
    if not line.startswith(ALIGN_MARKER_PREFIX):
        return "LEFT", line
    marker_end = line.find(ALIGN_MARKER_SUFFIX)
    if marker_end == -1:
        return "LEFT", line
    align_name = line[len(ALIGN_MARKER_PREFIX):marker_end].strip().upper()
    if align_name not in ALIGN_COMMANDS:
        return "LEFT", line
    return align_name, line[marker_end + len(ALIGN_MARKER_SUFFIX):]


def build_absolute_position_command(dot_offset: int) -> bytes:
    bounded_offset = max(0, min(int(dot_offset or 0), 65535))
    return CMD_ABSOLUTE_POSITION + bytes((bounded_offset % 256, bounded_offset // 256))


def get_raw_text_line_position_dots(align_name: str, line_text: str) -> int:
    text_length = min(len(str(line_text or "")), RAW_TEXT_COLUMNS)
    if align_name == "CENTER":
        inner_offset = max(0, (RAW_TEXT_BLOCK_WIDTH_DOTS - (text_length * RAW_TEXT_CHAR_WIDTH_DOTS)) // 2)
    elif align_name == "RIGHT":
        inner_offset = max(0, RAW_TEXT_BLOCK_WIDTH_DOTS - (text_length * RAW_TEXT_CHAR_WIDTH_DOTS))
    else:
        inner_offset = 0
    return RAW_TEXT_LEFT_GUTTER_DOTS + inner_offset


def make_print_payload(text: str) -> bytes:
    payload = bytearray()
    payload.extend(CMD_INIT)
    payload.extend(CMD_FONT_A)
    if cfg.ENCODING.lower().replace("-", "") in {"cp437", "ibm437"}:
        payload.extend(CMD_CODEPAGE_CP437)
    normalized_text = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized_text = normalized_text.rstrip("\n") + "\n"
    payload.extend(CMD_ALIGN_LEFT)
    for line in normalized_text.split("\n"):
        line_align, line_text = parse_aligned_text_line(line)
        payload.extend(CMD_ALIGN_LEFT)
        if line_text:
            payload.extend(build_absolute_position_command(get_raw_text_line_position_dots(line_align, line_text)))
        payload.extend(line_text.encode(cfg.ENCODING, errors="replace"))
        payload.extend(b"\r\n")
    payload.extend(b"\r\n" * max(0, cfg.FEED_LINES))
    if cfg.ENABLE_CUT:
        payload.extend(CMD_CUT_FULL)
    return bytes(payload)


def decode_data_url_image(data_url: str) -> bytes:
    if not isinstance(data_url, str) or not data_url.strip():
        raise PrintJobError("image_data_url must be a non-empty string", "failed", False)
    raw_value = data_url.strip()
    if "," not in raw_value:
        raise PrintJobError("image_data_url is not a valid data URL", "failed", False)
    header, encoded_payload = raw_value.split(",", 1)
    if ";base64" not in header.lower():
        raise PrintJobError("image_data_url must be base64 encoded", "failed", False)
    if not header.lower().startswith("data:image/png"):
        raise PrintJobError("image_data_url must be a PNG data URL", "failed", False)
    try:
        return base64.b64decode(encoded_payload, validate=True)
    except Exception as error:
        raise PrintJobError(f"failed to decode PNG payload: {error}", "failed", False) from error


def open_raster_image(data_url: str) -> Any:
    if Image is None:
        raise PrintJobError("Pillow is not installed on this agent", "failed", False)
    try:
        image = Image.open(BytesIO(decode_data_url_image(data_url)))
        image.load()
    except PrintJobError:
        raise
    except Exception as error:
        raise PrintJobError(f"failed to open PNG payload: {error}", "failed", False) from error

    if image.mode in {"RGBA", "LA"}:
        background = Image.new("RGB", image.size, "white")
        alpha = image.getchannel("A") if "A" in image.getbands() else None
        background.paste(image.convert("RGBA"), mask=alpha)
        return background
    if image.mode != "RGB":
        return image.convert("RGB")
    return image


def decode_printer_status(status_value: int) -> List[str]:
    status_map = [
        ("offline", getattr(win32print, "PRINTER_STATUS_OFFLINE", 0)),
        ("paper_out", getattr(win32print, "PRINTER_STATUS_PAPER_OUT", 0)),
        ("paper_jam", getattr(win32print, "PRINTER_STATUS_PAPER_JAM", 0)),
        ("paper_problem", getattr(win32print, "PRINTER_STATUS_PAPER_PROBLEM", 0)),
        ("error", getattr(win32print, "PRINTER_STATUS_ERROR", 0)),
        ("not_available", getattr(win32print, "PRINTER_STATUS_NOT_AVAILABLE", 0)),
        ("door_open", getattr(win32print, "PRINTER_STATUS_DOOR_OPEN", 0)),
        ("user_intervention", getattr(win32print, "PRINTER_STATUS_USER_INTERVENTION", 0)),
        ("output_bin_full", getattr(win32print, "PRINTER_STATUS_OUTPUT_BIN_FULL", 0)),
        ("manual_feed", getattr(win32print, "PRINTER_STATUS_MANUAL_FEED", 0)),
    ]
    active = []
    for label, flag in status_map:
        if flag and status_value & flag:
            active.append(label)
    return active


def decode_job_status(status_value: int) -> List[str]:
    status_map = [
        ("error", getattr(win32print, "JOB_STATUS_ERROR", 0)),
        ("offline", getattr(win32print, "JOB_STATUS_OFFLINE", 0)),
        ("paper_out", getattr(win32print, "JOB_STATUS_PAPEROUT", 0)),
        ("blocked", getattr(win32print, "JOB_STATUS_BLOCKED_DEVQ", 0)),
        ("user_intervention", getattr(win32print, "JOB_STATUS_USER_INTERVENTION", 0)),
        ("paused", getattr(win32print, "JOB_STATUS_PAUSED", 0)),
        ("printing", getattr(win32print, "JOB_STATUS_PRINTING", 0)),
        ("spooling", getattr(win32print, "JOB_STATUS_SPOOLING", 0)),
        ("printed", getattr(win32print, "JOB_STATUS_PRINTED", 0)),
        ("complete", getattr(win32print, "JOB_STATUS_COMPLETE", 0)),
        ("deleting", getattr(win32print, "JOB_STATUS_DELETING", 0)),
    ]
    active = []
    for label, flag in status_map:
        if flag and status_value & flag:
            active.append(label)
    return active


def is_non_error_active_job_state(active_job_states: List[str]) -> bool:
    if not active_job_states:
        return False
    allowed_states = {"printing", "spooling"}
    return all(state in allowed_states for state in active_job_states)


def ensure_printer_ready(printer_handle: Any, printer_name: str) -> None:
    printer_info = win32print.GetPrinter(printer_handle, 2)
    printer_status = int(printer_info.get("Status", 0) or 0)
    issues = decode_printer_status(printer_status)
    if issues:
        raise PrintJobError(f"printer {printer_name} not ready: {', '.join(issues)}", "failed", True)


def require_windows_gdi() -> None:
    if Image is None or ImageWin is None or win32print is None or win32ui is None or win32con is None or win32gui is None:
        raise PrintJobError(
            "Windows GDI printing dependencies are not available on this agent",
            "failed",
            False,
        )


def get_print_capabilities() -> Dict[str, Any]:
    raster_missing = []
    if Image is None:
        raster_missing.append("Pillow.Image")
    if ImageWin is None:
        raster_missing.append("Pillow.ImageWin")
    if win32print is None:
        raster_missing.append("pywin32.win32print")
    if win32ui is None:
        raster_missing.append("pywin32.win32ui")
    if win32con is None:
        raster_missing.append("pywin32.win32con")
    if win32gui is None:
        raster_missing.append("pywin32.win32gui")

    raster_supported = len(raster_missing) == 0
    if raster_supported:
        raster_detail = "Windows GDI raster print is available"
    else:
        raster_detail = "Windows GDI raster print dependencies are missing: " + ", ".join(raster_missing)

    raw_text_supported = win32print is not None
    raw_text_detail = "RAW text printing is available" if raw_text_supported else "pywin32.win32print is missing"

    return {
        "raw_text_supported": raw_text_supported,
        "raw_text_detail": raw_text_detail,
        "raster_print_supported": raster_supported,
        "raster_print_detail": raster_detail,
    }


def probe_primary_printer_ready() -> Dict[str, Any]:
    if not cfg.PRIMARY_PRINTER_NAME:
        return {"ready": False, "detail": "primary printer is not configured"}
    if win32print is None:
        return {"ready": False, "detail": "pywin32 is not installed or this is not running on Windows"}
    try:
        printer_handle = win32print.OpenPrinter(cfg.PRIMARY_PRINTER_NAME)
    except Exception as error:
        return {"ready": False, "detail": f"primary printer cannot be opened: {error}"}
    try:
        ensure_printer_ready(printer_handle, cfg.PRIMARY_PRINTER_NAME)
        return {"ready": True, "detail": f"primary printer ready: {cfg.PRIMARY_PRINTER_NAME}"}
    except Exception as error:
        return {"ready": False, "detail": str(error)}
    finally:
        win32print.ClosePrinter(printer_handle)


def mm_to_printer_px(mm_value: float, dpi_value: int) -> int:
    return int(round((float(mm_value) / 25.4) * max(1, int(dpi_value or 203))))


def scale_raster_image_for_printer(image: Any, printer_dc: Any, paper_width_mm: float) -> Any:
    printable_width_px = int(printer_dc.GetDeviceCaps(win32con.HORZRES) or 0)
    printable_height_px = int(printer_dc.GetDeviceCaps(win32con.VERTRES) or 0)
    dpi_x = int(printer_dc.GetDeviceCaps(win32con.LOGPIXELSX) or 203)

    if printable_width_px <= 0 or printable_height_px <= 0:
        raise PrintJobError("printer did not report printable area for raster print", "failed", True)

    requested_width_px = int(round((max(40.0, min(120.0, float(paper_width_mm or 80.0))) / 25.4) * dpi_x))
    side_margin_px = max(0, mm_to_printer_px(cfg.RASTER_SIDE_MARGIN_MM, dpi_x))
    max_canvas_width_px = max(1, printable_width_px)
    target_width_px = max(1, min(max_canvas_width_px, requested_width_px))
    content_target_width_px = max(1, target_width_px - (side_margin_px * 2))
    source_width, source_height = image.size
    if source_width <= 0 or source_height <= 0:
        raise PrintJobError("invalid raster image size", "failed", False)

    scale_ratio = content_target_width_px / float(source_width)
    target_height_px = max(1, int(round(source_height * scale_ratio)))

    if content_target_width_px == source_width and target_height_px == source_height:
        return image
    return image.resize((content_target_width_px, target_height_px), Image.LANCZOS)


def send_raster_to_printer(printer_name: str, image_data_url: str, document_name: str, paper_width_mm: float, paper_height_mm: float = 250.0) -> Dict[str, Any]:
    require_windows_gdi()
    source_image = open_raster_image(image_data_url)
    printer_handle = win32print.OpenPrinter(printer_name)
    printer_dc = win32ui.CreateDC()
    spooler_job_id: Optional[int] = None
    try:
        ensure_printer_ready(printer_handle, printer_name)
        baseline_job_count = 0
        if cfg.VERIFY_AFTER_SUBMIT:
            printer_info_before = win32print.GetPrinter(printer_handle, 2)
            baseline_job_count = int(printer_info_before.get("cJobs", 0) or 0)

        printer_dc.CreatePrinterDC(printer_name)
        raster_image = scale_raster_image_for_printer(source_image, printer_dc, paper_width_mm)
        printable_width_px = int(printer_dc.GetDeviceCaps(win32con.HORZRES) or 0)
        physical_width_px = int(printer_dc.GetDeviceCaps(win32con.PHYSICALWIDTH) or 0)
        dpi_x = int(printer_dc.GetDeviceCaps(win32con.LOGPIXELSX) or 203)
        physical_offset_x = int(printer_dc.GetDeviceCaps(win32con.PHYSICALOFFSETX) or 0)
        image_width_px, image_height_px = raster_image.size
        max_draw_x = max(0, printable_width_px - image_width_px)
        min_draw_x = -physical_offset_x if physical_offset_x > 0 else 0
        centered_x_on_printable = max(0, (printable_width_px - image_width_px) // 2)
        max_plausible_physical = printable_width_px + mm_to_printer_px(40, dpi_x)
        physical_width_plausible = 0 < physical_width_px <= max_plausible_physical
        right_hardware_margin_px = 0
        center_guard_margin_px = 0
        centerable_width_px = printable_width_px
        side_margin_px = max(0, mm_to_printer_px(cfg.RASTER_SIDE_MARGIN_MM, dpi_x))
        if physical_width_plausible:
            right_hardware_margin_px = max(0, physical_width_px - physical_offset_x - printable_width_px)
            center_guard_margin_px = max(physical_offset_x, right_hardware_margin_px) + side_margin_px
        elif physical_width_px > 0:
            logging.warning(
                "physical_width_px=%s seems implausible vs printable_width_px=%s (max_plausible=%s); using printable-area centering",
                physical_width_px, printable_width_px, max_plausible_physical,
            )
        base_draw_x = centered_x_on_printable
        calibrated_draw_x = base_draw_x + mm_to_printer_px(cfg.RASTER_SHIFT_X_MM, dpi_x)
        draw_x = min(max(min_draw_x, calibrated_draw_x), max_draw_x)
        draw_y = 0

        st.last_raster_layout.update({
            "printable_width_px": printable_width_px,
            "physical_width_px": physical_width_px,
            "physical_offset_x_px": physical_offset_x,
            "physical_right_margin_px": right_hardware_margin_px,
            "dpi_x": dpi_x,
            "side_margin_px": side_margin_px,
            "center_guard_margin_px": center_guard_margin_px,
            "centerable_width_px": centerable_width_px,
            "base_draw_x_px": base_draw_x,
            "max_draw_x_px": max_draw_x,
            "min_draw_x_px": min_draw_x,
            "image_width_px": image_width_px,
            "image_height_px": image_height_px,
            "requested_paper_width_mm": paper_width_mm,
            "requested_paper_height_mm": paper_height_mm,
            "requested_content_width_px": max(1, mm_to_printer_px(float(paper_width_mm or 80.0), dpi_x) - (side_margin_px * 2)),
            "content_width_px": image_width_px,
            "content_height_px": image_height_px,
            "draw_x_px": draw_x,
            "printer_name": printer_name,
        })

        logging.info(
            "raster print layout printer=%s printable_width=%s physical_width=%s physical_offset_x=%s "
            "image_width=%s image_height=%s side_margin_mm=%s base_draw_x=%s raster_shift_x_mm=%s min_draw_x=%s draw_x=%s",
            printer_name, printable_width_px, physical_width_px, physical_offset_x,
            image_width_px, image_height_px, cfg.RASTER_SIDE_MARGIN_MM, base_draw_x, cfg.RASTER_SHIFT_X_MM, min_draw_x, draw_x,
        )

        start_doc_result = printer_dc.StartDoc(document_name)
        if isinstance(start_doc_result, int) and start_doc_result > 0:
            spooler_job_id = int(start_doc_result)
        printer_dc.StartPage()
        dib = ImageWin.Dib(raster_image)
        dib.draw(
            printer_dc.GetHandleOutput(),
            (draw_x, draw_y, draw_x + image_width_px, draw_y + image_height_px),
        )
        printer_dc.EndPage()
        printer_dc.EndDoc()

        if not cfg.VERIFY_AFTER_SUBMIT:
            detail = "raster job submitted to Windows spooler"
            if spooler_job_id:
                detail += f" as job {spooler_job_id}"
            return {"verification_state": "submitted", "verification_detail": detail}

        if spooler_job_id:
            try:
                return verify_print_job(printer_handle, printer_name, spooler_job_id, baseline_job_count)
            except Exception:
                logging.warning(
                    "raster verification by job id failed printer=%s job_id=%s; falling back to queue-count verification",
                    printer_name, spooler_job_id, exc_info=True,
                )
        return verify_print_job_by_count(printer_handle, printer_name, baseline_job_count)
    except Exception as error:
        if spooler_job_id is not None:
            if isinstance(error, PrintJobError):
                error.spooler_job_id = error.spooler_job_id or spooler_job_id
            else:
                raise PrintJobError(str(error), "failed", True, spooler_job_id) from error
        raise
    finally:
        try:
            printer_dc.DeleteDC()
        except Exception:
            pass
        win32print.ClosePrinter(printer_handle)


def send_raster_to_printer_with_retry(printer_name: str, image_data_url: str, document_name: str, paper_width_mm: float, paper_height_mm: float = 250.0) -> Dict[str, Any]:
    total_attempts = cfg.PRINT_RETRY_ATTEMPTS + 1
    last_exc: Optional[Exception] = None
    for attempt_number in range(1, total_attempts + 1):
        try:
            return send_raster_to_printer(printer_name, image_data_url, document_name, paper_width_mm, paper_height_mm)
        except Exception as error:
            last_exc = error
            error_info = classify_print_error(error)
            if error_info["status"] == "uncertain" or attempt_number >= total_attempts:
                break
            if cfg.PRINT_RETRY_DELAY_SECONDS > 0:
                time.sleep(cfg.PRINT_RETRY_DELAY_SECONDS)
    if last_exc:
        raise last_exc
    raise PrintJobError(f"printer {printer_name} failed without an error detail", "failed", True)


def send_raw_to_printer(printer_name: str, payload: bytes, document_name: str) -> Dict[str, Any]:
    if win32print is None:
        raise PrintJobError("pywin32 is not installed or this is not running on Windows", "failed", True)
    printer_handle = win32print.OpenPrinter(printer_name)
    spooler_job_id: Optional[int] = None
    try:
        ensure_printer_ready(printer_handle, printer_name)
        baseline_job_count = 0
        if cfg.VERIFY_AFTER_SUBMIT:
            printer_info_before = win32print.GetPrinter(printer_handle, 2)
            baseline_job_count = int(printer_info_before.get("cJobs", 0) or 0)
        job_info = (document_name, None, "RAW")
        job_id = win32print.StartDocPrinter(printer_handle, 1, job_info)
        spooler_job_id = int(job_id)
        try:
            win32print.StartPagePrinter(printer_handle)
            win32print.WritePrinter(printer_handle, payload)
            win32print.EndPagePrinter(printer_handle)
        finally:
            win32print.EndDocPrinter(printer_handle)
        if not cfg.VERIFY_AFTER_SUBMIT:
            return {
                "verification_state": "submitted",
                "verification_detail": f"raw job submitted to Windows spooler as job {job_id}",
            }
        return verify_print_job(printer_handle, printer_name, job_id, baseline_job_count)
    except Exception as error:
        if spooler_job_id is not None:
            if isinstance(error, PrintJobError):
                error.spooler_job_id = error.spooler_job_id or spooler_job_id
            else:
                wrapped_error = PrintJobError(str(error), "failed", True, spooler_job_id)
                raise wrapped_error from error
        raise
    finally:
        win32print.ClosePrinter(printer_handle)


def send_raw_to_printer_with_retry(printer_name: str, payload: bytes, document_name: str) -> Dict[str, Any]:
    total_attempts = cfg.PRINT_RETRY_ATTEMPTS + 1
    last_exc: Optional[Exception] = None
    for attempt_number in range(1, total_attempts + 1):
        try:
            return send_raw_to_printer(printer_name, payload, document_name)
        except Exception as error:
            last_exc = error
            error_info = classify_print_error(error)
            if error_info["status"] == "uncertain" or attempt_number >= total_attempts:
                break
            if cfg.PRINT_RETRY_DELAY_SECONDS > 0:
                time.sleep(cfg.PRINT_RETRY_DELAY_SECONDS)
    if last_exc:
        raise last_exc
    raise PrintJobError(f"printer {printer_name} failed without an error detail", "failed", True)


def send_job_to_printer_with_retry(job, printer_name: str, document_name: str) -> Dict[str, Any]:
    if job.print_format == "raster_png":
        return send_raster_to_printer_with_retry(printer_name, job.image_data_url, document_name, job.paper_width_mm, job.paper_height_mm)
    return send_raw_to_printer_with_retry(printer_name, make_print_payload(job.text), document_name)


def classify_print_error(error: Exception) -> Dict[str, Any]:
    if isinstance(error, PrintJobError):
        return {
            "status": error.terminal_status,
            "allow_failover": error.allow_failover,
            "spooler_job_id": error.spooler_job_id,
        }
    return {"status": "failed", "allow_failover": True, "spooler_job_id": None}


def get_spooler_job_states(printer_handle: Any, spooler_job_id: int) -> List[str]:
    job_info = win32print.GetJob(printer_handle, spooler_job_id, 1)
    return decode_job_status(int(job_info.get("Status", 0) or 0))


def cancel_spooler_job(printer_name: str, spooler_job_id: Optional[int]) -> Dict[str, Any]:
    if not cfg.CANCEL_PRIMARY_BEFORE_FALLBACK:
        return {"ok": True, "status": "skipped", "detail": "primary spooler cancel disabled by config"}
    if win32print is None:
        return {"ok": False, "status": "failed", "detail": "pywin32 is not installed or this is not running on Windows"}
    if not spooler_job_id:
        return {"ok": True, "status": "not_required", "detail": "primary job was not accepted by spooler"}

    try:
        printer_handle = win32print.OpenPrinter(printer_name)
    except Exception as error:
        return {"ok": False, "status": "failed", "detail": f"failed to open primary printer for cancel: {error}"}

    try:
        try:
            get_spooler_job_states(printer_handle, spooler_job_id)
        except Exception:
            return {"ok": True, "status": "already_absent", "detail": f"primary spooler job {spooler_job_id} is already absent"}

        cancel_command = getattr(win32print, "JOB_CONTROL_CANCEL", 3)
        try:
            win32print.SetJob(printer_handle, spooler_job_id, 0, None, cancel_command)
        except Exception as error:
            return {"ok": False, "status": "failed", "detail": f"failed to cancel primary spooler job {spooler_job_id}: {error}"}

        deadline = time.monotonic() + cfg.SPOOLER_CANCEL_TIMEOUT_SECONDS
        last_states: List[str] = []
        while time.monotonic() < deadline:
            try:
                last_states = get_spooler_job_states(printer_handle, spooler_job_id)
            except Exception:
                return {"ok": True, "status": "cancelled", "detail": f"primary spooler job {spooler_job_id} cancelled before fallback"}
            time.sleep(cfg.SPOOLER_CANCEL_POLL_INTERVAL_SECONDS)

        state_detail = ", ".join(last_states) if last_states else "still present"
        return {"ok": False, "status": "unconfirmed", "detail": f"primary spooler job {spooler_job_id} cancel was not confirmed: {state_detail}"}
    finally:
        win32print.ClosePrinter(printer_handle)


def spooler_cancel_attempt_status(cancel_status: str) -> str:
    status_map = {
        "skipped": "cancel_skipped",
        "not_required": "cancel_not_required",
        "already_absent": "cancel_already_absent",
        "cancelled": "cancel_confirmed",
        "unconfirmed": "cancel_unconfirmed",
        "failed": "cancel_failed",
    }
    return status_map.get(cancel_status, "cancel_" + cancel_status)


def list_installed_printers() -> List[Dict[str, Any]]:
    if win32print is None:
        return []
    try:
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        raw_printers = win32print.EnumPrinters(flags, None, 2)
    except Exception:
        logging.exception("failed to enumerate installed printers")
        return []

    default_printer = ""
    try:
        default_printer = cfg.normalize_printer_name(win32print.GetDefaultPrinter())
    except Exception:
        default_printer = ""

    printers: List[Dict[str, Any]] = []
    seen = set()
    for item in raw_printers:
        name = cfg.normalize_printer_name(item.get("pPrinterName"))
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        printers.append({
            "name": name,
            "port": cfg.normalize_printer_name(item.get("pPortName")),
            "driver": cfg.normalize_printer_name(item.get("pDriverName")),
            "location": cfg.normalize_printer_name(item.get("pLocation")),
            "comment": cfg.normalize_printer_name(item.get("pComment")),
            "is_default": bool(default_printer and key == default_printer.lower()),
        })

    printers.sort(key=lambda item: (not item["is_default"], item["name"].lower()))
    return printers


def verify_print_job(printer_handle: Any, printer_name: str, job_id: int, baseline_job_count: int) -> Dict[str, Any]:
    deadline = time.monotonic() + cfg.VERIFY_TIMEOUT_SECONDS
    last_job_state = ""
    job_seen = False
    completed_seen = False
    disappeared_after_seen = False

    while time.monotonic() < deadline:
        ensure_printer_ready(printer_handle, printer_name)
        try:
            job_info = win32print.GetJob(printer_handle, job_id, 1)
        except Exception:
            printer_info = win32print.GetPrinter(printer_handle, 2)
            current_job_count = int(printer_info.get("cJobs", 0) or 0)
            if job_seen and (completed_seen or current_job_count <= baseline_job_count):
                disappeared_after_seen = True
                break
            time.sleep(cfg.VERIFY_POLL_INTERVAL_SECONDS)
            continue

        job_seen = True
        job_status = int(job_info.get("Status", 0) or 0)
        active_job_states = decode_job_status(job_status)
        bad_job_states = [s for s in active_job_states if s in {"error", "offline", "paper_out", "blocked", "user_intervention"}]
        if bad_job_states:
            raise PrintJobError(f"printer {printer_name} job error: {', '.join(bad_job_states)}", "failed", True)
        if any(s in active_job_states for s in {"printed", "complete", "deleting"}):
            completed_seen = True
            detail = ", ".join(active_job_states) if active_job_states else "complete"
            return {"verification_state": "confirmed", "verification_detail": f"spooler confirmed completion: {detail}"}
        if active_job_states:
            last_job_state = ", ".join(active_job_states)
        time.sleep(cfg.VERIFY_POLL_INTERVAL_SECONDS)

    if disappeared_after_seen and not completed_seen:
        detail = last_job_state or "job disappeared from spooler after submission"
        return {"verification_state": "spooler_cleared", "verification_detail": f"spooler cleared job without explicit completion flag: {detail}"}
    if is_non_error_active_job_state([s.strip() for s in last_job_state.split(",") if s.strip()]):
        raise PrintJobError(
            f"printer {printer_name} did not confirm print completion before timeout: {last_job_state}",
            "uncertain", False, job_id,
        )
    if last_job_state:
        raise PrintJobError(
            f"printer {printer_name} did not confirm print completion: {last_job_state}",
            "uncertain", False, job_id,
        )
    if not job_seen:
        raise PrintJobError(
            f"printer {printer_name} did not confirm the submitted job in spooler",
            "uncertain", False, job_id,
        )
    raise PrintJobError(
        f"printer {printer_name} did not confirm print completion",
        "uncertain", False, job_id,
    )


def verify_print_job_by_count(printer_handle: Any, printer_name: str, baseline_job_count: int) -> Dict[str, Any]:
    deadline = time.monotonic() + cfg.VERIFY_TIMEOUT_SECONDS
    seen_growth = False
    highest_job_count = baseline_job_count

    while time.monotonic() < deadline:
        ensure_printer_ready(printer_handle, printer_name)
        printer_info = win32print.GetPrinter(printer_handle, 2)
        current_job_count = int(printer_info.get("cJobs", 0) or 0)
        if current_job_count > highest_job_count:
            highest_job_count = current_job_count
            seen_growth = True
        if seen_growth and current_job_count <= baseline_job_count:
            return {
                "verification_state": "spooler_cleared",
                "verification_detail": f"spooler queue returned to baseline after raster job (max jobs seen: {highest_job_count})",
            }
        time.sleep(cfg.VERIFY_POLL_INTERVAL_SECONDS)

    if seen_growth:
        return {
            "verification_state": "spooling",
            "verification_detail": f"raster job entered spooler but queue has not returned to baseline before timeout (current jobs: {highest_job_count})",
        }
    raise PrintJobError(
        f"printer {printer_name} did not confirm raster job submission in spooler",
        "uncertain", False,
    )
