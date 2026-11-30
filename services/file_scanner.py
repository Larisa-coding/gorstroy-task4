"""Поиск крупных файлов по метаданным. Содержимое не читается."""

from __future__ import annotations

import heapq
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

from config import DEFAULT_MAX_DEPTH, MAX_DEPTH_CAP, MAX_SCAN_FILES, TOP_FILES
from services.diagnostic_service import human_bytes


class ScanRejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def is_forbidden(path: Path) -> bool:
    text = str(path)
    if text == "/" or path.parent == path:
        return True
    for prefix in ("/proc", "/sys", "/dev"):
        if text == prefix or text.startswith(prefix + os.sep):
            return True
    return False


def validate_scan_path(raw: object) -> Path:
    if not isinstance(raw, str):
        raise ScanRejected("invalid_path", "Путь должен быть строкой")
    cleaned = raw.strip()
    if not cleaned:
        raise ScanRejected("empty_path", "Укажите каталог для поиска")
    if "\x00" in cleaned:
        raise ScanRejected("invalid_path", "Недопустимый путь")
    if len(cleaned) > 4096:
        raise ScanRejected("invalid_path", "Путь слишком длинный")

    candidate = Path(cleaned).expanduser()
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    try:
        if not candidate.exists():
            raise ScanRejected("not_found", "Путь не существует")
        resolved = candidate.resolve(strict=True)
    except ScanRejected:
        raise
    except FileNotFoundError as exc:
        raise ScanRejected("not_found", "Путь не существует") from exc
    except OSError as exc:
        raise ScanRejected("unavailable", "Путь недоступен") from exc

    if is_forbidden(resolved):
        text = str(resolved)
        if text in {"/proc", "/sys", "/dev"} or text.startswith(("/proc/", "/sys/", "/dev/")):
            raise ScanRejected(
                "forbidden_path",
                "Сканирование системных каталогов /proc, /sys и /dev запрещено. "
                "Их можно видеть в таблице разделов, но не выбирать для поиска крупных файлов.",
            )
        raise ScanRejected(
            "forbidden_path",
            "Сканирование корня файловой системы запрещено. Выберите конкретный каталог с данными.",
        )

    try:
        info = resolved.stat()
    except OSError as exc:
        raise ScanRejected("unavailable", "Путь недоступен") from exc
    if not stat.S_ISDIR(info.st_mode):
        raise ScanRejected("not_directory", "Указанный путь не является каталогом")
    return resolved


def resolve_max_depth(value: object) -> int:
    if value is None or value == "":
        return DEFAULT_MAX_DEPTH
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ScanRejected("invalid_depth", f"Глубина должна быть целым числом от 0 до {MAX_DEPTH_CAP}")
    if isinstance(value, float) and not value.is_integer():
        raise ScanRejected("invalid_depth", f"Глубина должна быть целым числом от 0 до {MAX_DEPTH_CAP}")
    try:
        depth = int(value)
    except (TypeError, ValueError) as exc:
        raise ScanRejected(
            "invalid_depth",
            f"Глубина должна быть целым числом от 0 до {MAX_DEPTH_CAP}",
        ) from exc
    if depth < 0 or depth > MAX_DEPTH_CAP:
        raise ScanRejected("invalid_depth", f"Глубина должна быть целым числом от 0 до {MAX_DEPTH_CAP}")
    return depth


def suggest_scan_path() -> str:
    candidates: list[Path] = []
    try:
        candidates.append(Path.home())
    except (RuntimeError, OSError):
        pass
    candidates.append(Path("/tmp"))
    candidates.append(Path.cwd())
    for candidate in candidates:
        try:
            return str(validate_scan_path(str(candidate)))
        except ScanRejected:
            continue
    return ""


def _relative_depth(root: str, start: str) -> int:
    rel = os.path.relpath(root, start)
    if rel in {".", ""}:
        return 0
    if rel.startswith(".."):
        return 0
    return rel.count(os.sep) + 1


def _child_is_protected(root: str, name: str) -> bool:
    try:
        resolved = (Path(root) / name).resolve(strict=False)
    except OSError:
        return False
    return is_forbidden(resolved)


def _mtime(stamp: float) -> tuple[int | None, str]:
    try:
        moment = datetime.fromtimestamp(stamp, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None, ""
    return int(stamp), moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def scan_directory(
    path: object,
    max_depth: object = None,
    *,
    stat_func=None,
    walk_func=None,
) -> dict:
    resolved = validate_scan_path(path)
    depth_limit = resolve_max_depth(max_depth)
    stat_impl = stat_func or os.lstat
    walk_impl = walk_func or os.walk
    start = str(resolved)

    skipped_errors = 0
    skipped_protected = 0
    files_seen = 0
    truncated = False
    depth_limited = False
    stopped_reason = None
    stop = False
    heap: list[tuple[int, int, dict]] = []
    sequence = 0

    def on_error(err: OSError) -> None:
        nonlocal skipped_errors
        skipped_errors += 1
        _ = err

    for root, dirs, files in walk_impl(start, topdown=True, onerror=on_error, followlinks=False):
        if stop:
            dirs[:] = []
            continue
        depth = _relative_depth(root, start)
        if depth > depth_limit:
            dirs[:] = []
            continue
        if depth >= depth_limit:
            if dirs:
                depth_limited = True
            dirs[:] = []
        else:
            kept: list[str] = []
            for name in dirs:
                if _child_is_protected(root, name):
                    skipped_protected += 1
                    continue
                kept.append(name)
            dirs[:] = kept

        for name in files:
            if files_seen >= MAX_SCAN_FILES:
                truncated = True
                stopped_reason = "Достигнут лимит просмотренных файлов"
                stop = True
                dirs[:] = []
                break
            full = os.path.join(root, name)
            files_seen += 1
            try:
                info = stat_impl(full)
            except OSError:
                skipped_errors += 1
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            size = int(info.st_size)
            mtime_unix, mtime_iso = _mtime(info.st_mtime)
            record = {
                "name": name,
                "path": full,
                "size_bytes": size,
                "size_human": human_bytes(size),
                "mtime_unix": mtime_unix,
                "mtime_iso": mtime_iso,
            }
            sequence += 1
            if len(heap) < TOP_FILES:
                heapq.heappush(heap, (size, sequence, record))
            elif size > heap[0][0]:
                heapq.heapreplace(heap, (size, sequence, record))

    found = [item[2] for item in sorted(heap, key=lambda row: (-row[0], row[2]["path"]))]
    if truncated:
        message = stopped_reason
    elif not found and skipped_errors:
        message = "Каталог недоступен для чтения или файлы в нём пропущены."
    elif not found:
        message = "В выбранном каталоге файлы не найдены с учётом глубины."
    elif skipped_errors:
        message = "Часть путей недоступна и пропущена. Список собран по тем файлам, чей stat удался."
    else:
        message = None

    return {
        "ok": True,
        "path": start,
        "max_depth": depth_limit,
        "max_files": MAX_SCAN_FILES,
        "files_seen": files_seen,
        "truncated": truncated,
        "depth_limited": depth_limited,
        "stopped_reason": stopped_reason,
        "skipped_errors": skipped_errors,
        "skipped_protected": skipped_protected,
        "message": message,
        "files": found,
    }
