"""История диагностики: только строки SQLite."""

from __future__ import annotations

import sqlite3

from flask import Blueprint, current_app, jsonify

from database.db import clear_history, list_history
from routes.common import json_error
from services.diagnostic_service import human_bytes

history_bp = Blueprint("history", __name__)


def _with_humans(items: list[dict]) -> list[dict]:
    enriched = []
    for item in items:
        row = dict(item)
        row["total_human"] = human_bytes(row["total_bytes"])
        row["free_human"] = human_bytes(row["free_bytes"])
        enriched.append(row)
    return enriched


@history_bp.route("/api/history", methods=["GET"])
def api_history_list():
    try:
        items = list_history(current_app.config["DB_PATH"])
    except sqlite3.Error:
        current_app.logger.exception("Чтение истории не выполнено")
        return json_error("history_failed", "Не удалось прочитать историю диагностики", 500)
    return jsonify({"ok": True, "items": _with_humans(items)})


@history_bp.route("/api/history", methods=["DELETE"])
def api_history_clear():
    try:
        deleted = clear_history(current_app.config["DB_PATH"])
    except sqlite3.Error:
        current_app.logger.exception("Очистка истории не выполнена")
        return json_error("history_failed", "Не удалось очистить историю диагностики", 500)
    return jsonify({"ok": True, "deleted": deleted})
