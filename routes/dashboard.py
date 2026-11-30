"""Главная страница."""

from __future__ import annotations

from flask import Blueprint, make_response, render_template

from config import CRITICAL_PERCENT, WARNING_PERCENT
from services.diagnostic_service import format_percent_ru
from services.disk_service import load_disk_view
from services.file_scanner import suggest_scan_path
from services.inode_service import collect_inodes

dashboard_bp = Blueprint("dashboard", __name__)


def _server_proof() -> dict | None:
    """Снимок для HTML: те же живые измерения, история не пишется."""
    try:
        view = load_disk_view(False)
    except Exception:
        return None
    summary = view.get("summary") or {}
    percent = summary.get("percent")
    part = next(
        (row for row in view.get("partitions") or [] if row.get("included_in_summary")),
        None,
    )
    inode = None
    try:
        payload = collect_inodes()
        entries = [row for row in payload.get("entries") or [] if row.get("percent") is not None]
        if payload.get("supported") and entries:
            entry = entries[0]
            inode = {
                "filesystem": entry.get("filesystem") or "",
                "mountpoint": entry.get("mountpoint") or "",
                "percent": format_percent_ru(float(entry["percent"])),
            }
    except Exception:
        inode = None
    return {
        "checked_at": view.get("checked_at") or "",
        "percent": format_percent_ru(float(percent)) if percent is not None else "—",
        "device": (part or {}).get("device") or "",
        "mountpoint": (part or {}).get("mountpoint") or "",
        "inode": inode,
    }


@dashboard_bp.route("/", methods=["GET"])
def index():
    try:
        default_scan_path = suggest_scan_path()
    except Exception:
        default_scan_path = "/tmp"
    response = make_response(
        render_template(
            "index.html",
            default_scan_path=default_scan_path,
            warning_percent=WARNING_PERCENT,
            critical_percent=CRITICAL_PERCENT,
            server_proof=_server_proof(),
        )
    )
    response.headers["Cache-Control"] = "no-store"
    return response
