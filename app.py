"""Сервер DiskGuard.

Без переменной PORT слушает только 127.0.0.1:5000.
Если платформа задала PORT, слушает 0.0.0.0 и этот порт.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from flask import Flask, jsonify, request

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from database.db import init_db
from routes.dashboard import dashboard_bp
from routes.diagnostics import diagnostics_bp
from routes.history import history_bp


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(ROOT / "templates"),
        static_folder=str(ROOT / "static"),
    )
    app.config["JSON_AS_ASCII"] = False
    try:
        app.json.ensure_ascii = False
    except Exception:
        pass
    path = db_path or str(ROOT / "data" / "history.db")
    app.config["DB_PATH"] = path
    init_db(path)

    app.register_blueprint(dashboard_bp)
    app.register_blueprint(diagnostics_bp)
    app.register_blueprint(history_bp)

    @app.after_request
    def _api_no_store(response):
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(404)
    def _not_found(err):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": {"code": "not_found", "message": "Ресурс не найден"}}), 404
        return err

    @app.errorhandler(405)
    def _method_not_allowed(err):
        if request.path.startswith("/api/"):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {"code": "method_not_allowed", "message": "Метод не поддерживается"},
                    }
                ),
                405,
            )
        return err

    return app


def listen_address() -> tuple[str, int]:
    """Локальный адрес, либо 0.0.0.0 и порт платформы."""
    raw = os.environ.get("PORT")
    if raw is None or raw.strip() == "":
        return "127.0.0.1", 5000
    try:
        port = int(raw)
    except ValueError as exc:
        raise SystemExit(f"PORT must be an integer, got {raw!r}") from exc
    if not 1 <= port <= 65535:
        raise SystemExit(f"PORT must be between 1 and 65535, got {port}")
    return "0.0.0.0", port


if __name__ == "__main__":
    application = create_app()
    host, port = listen_address()
    print(f"DiskGuard: http://{host}:{port}", flush=True)
    application.run(host=host, port=port, debug=False, use_reloader=False)
