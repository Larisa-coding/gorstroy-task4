"""API дисков, проверки, сканирования и inode."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from routes.common import demo_requested, json_error
from services.disk_service import load_disk_view, run_check
from services.file_scanner import ScanRejected, scan_directory
from services.inode_service import apply_demo_inodes, collect_inodes

diagnostics_bp = Blueprint("diagnostics", __name__)


@diagnostics_bp.route("/api/disks", methods=["GET"])
def api_disks():
    try:
        payload = load_disk_view(demo_requested(request))
    except Exception:
        current_app.logger.exception("Не удалось прочитать диски")
        return json_error("disk_read_failed", "Не удалось прочитать состояние дисков", 500)
    return jsonify(payload)


@diagnostics_bp.route("/api/check", methods=["POST"])
def api_check():
    try:
        payload = run_check(current_app.config["DB_PATH"], demo_requested(request))
    except Exception:
        current_app.logger.exception("Проверка дисков не выполнена")
        return json_error("check_failed", "Не удалось выполнить проверку дисков", 500)
    return jsonify(payload)


@diagnostics_bp.route("/api/scan", methods=["POST"])
def api_scan():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return json_error("invalid_json", "Ожидается JSON-объект с полем path", 400)
    try:
        result = scan_directory(payload.get("path"), payload.get("max_depth"))
    except ScanRejected as exc:
        return json_error(exc.code, exc.message, 400)
    except Exception:
        current_app.logger.exception("Сканирование каталога не выполнено")
        return json_error("scan_failed", "Не удалось просмотреть каталог", 500)
    return jsonify(result)


@diagnostics_bp.route("/api/inodes", methods=["GET"])
def api_inodes():
    try:
        payload = collect_inodes()
        if demo_requested(request):
            payload = apply_demo_inodes(payload)
    except Exception:
        current_app.logger.exception("Чтение inode не выполнено")
        return json_error("inode_read_failed", "Не удалось прочитать inode", 500)
    return jsonify(payload)
