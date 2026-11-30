"""Общие JSON-ответы."""

from __future__ import annotations

from flask import jsonify


def json_error(code: str, message: str, status: int):
    return jsonify({"ok": False, "error": {"code": code, "message": message}}), status


def demo_requested(request) -> bool:
    raw = request.args.get("demo")
    if isinstance(raw, str) and raw.strip().lower() in {"1", "true", "yes"}:
        return True
    payload = request.get_json(silent=True)
    if isinstance(payload, dict):
        flag = payload.get("demo")
        if flag is True:
            return True
        if isinstance(flag, str) and flag.strip().lower() in {"1", "true", "yes"}:
            return True
        if type(flag) is int and flag == 1:
            return True
    return False
