"""Главная страница."""

from __future__ import annotations

from flask import Blueprint, render_template

from config import CRITICAL_PERCENT, WARNING_PERCENT
from services.file_scanner import suggest_scan_path

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/", methods=["GET"])
def index():
    try:
        default_scan_path = suggest_scan_path()
    except Exception:
        default_scan_path = "/tmp"
    return render_template(
        "index.html",
        default_scan_path=default_scan_path,
        warning_percent=WARNING_PERCENT,
        critical_percent=CRITICAL_PERCENT,
    )
