from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

import agent.config as cfg


@dataclass
class PrintJob:
    job_id: str
    text: str
    copies: int
    source: str = ""
    project_name: str = ""
    print_format: str = "raw_text"
    image_data_url: str = ""
    paper_width_mm: float = 80.0
    paper_height_mm: float = 250.0
    summary: str = ""
    status: str = "queued"
    created_at: str = field(default_factory=cfg.utc_now)
    updated_at: str = field(default_factory=cfg.utc_now)
    error: Optional[str] = None
    recovery_note: Optional[str] = None
    target_printer: str = ""
    used_fallback: bool = False
    verification_state: str = ""
    verification_detail: Optional[str] = None
    attempts: List[Dict[str, Any]] = field(default_factory=list)

    def public_dict(self, include_text: bool = False) -> Dict[str, Any]:
        data = asdict(self)
        if not include_text:
            data.pop("text", None)
            data.pop("image_data_url", None)
        return data


class PrintJobError(RuntimeError):
    def __init__(
        self,
        message: str,
        terminal_status: str = "failed",
        allow_failover: bool = True,
        spooler_job_id: Optional[int] = None,
    ):
        super().__init__(message)
        self.terminal_status = terminal_status
        self.allow_failover = allow_failover
        self.spooler_job_id = spooler_job_id


def normalize_print_format(value) -> str:
    if not isinstance(value, str):
        return "raw_text"
    normalized = value.strip().lower()
    if normalized in {"raw_text", "raster_png"}:
        return normalized
    return "raw_text"
