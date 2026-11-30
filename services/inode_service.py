"""Inode через фиксированную команду df -i. shell не используется."""

from __future__ import annotations

import copy
import subprocess

from config import DEMO_INODE_PERCENT
from services.diagnostic_service import DEMO_BANNER, calc_percent, classify

DF_TIMEOUT_SECONDS = 8


class UnknownDfFormat(Exception):
    """Вывод df -i не похож на поддерживаемую таблицу."""


def _entry(filesystem: str, mountpoint: str, total: int, used: int, free: int) -> dict:
    percent = calc_percent(used, total)
    return {
        "filesystem": filesystem,
        "mountpoint": mountpoint,
        "inodes_total": total,
        "inodes_used": used,
        "inodes_free": free,
        "percent": percent,
        "status": classify(percent),
        "included_in_summary": True,
        "note": None,
    }


def _parse_linux(lines: list[str]) -> list[dict]:
    rows: list[dict] = []
    pending: str | None = None
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        if pending:
            parts = pending.split() + parts
            pending = None
        if len(parts) < 6 or not parts[1].isdigit():
            pending = line
            continue
        try:
            total = int(parts[1])
            used = int(parts[2])
            free = int(parts[3])
        except ValueError:
            continue
        mount = " ".join(parts[5:])
        rows.append(_entry(parts[0], mount, total, used, free))
    return rows


def _parse_macos(lines: list[str]) -> list[dict]:
    rows: list[dict] = []
    for raw in lines[1:]:
        parts = raw.split()
        if len(parts) < 6 or not parts[-2].endswith("%"):
            continue
        try:
            free = int(parts[-3])
            used = int(parts[-4])
        except ValueError:
            continue
        total = used + free
        rows.append(_entry(parts[0], parts[-1], total, used, free))
    return rows


def parse_df_i_output(text: str) -> list[dict]:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise UnknownDfFormat("empty")
    header = lines[0].lower()
    if "inodes" in header and "iuse%" in header:
        return _parse_linux(lines[1:])
    if "%iused" in header:
        return _parse_macos(lines)
    raise UnknownDfFormat(header[:160])


def _summarize(entries: list[dict]) -> dict:
    seen: set[str] = set()
    total = used = free = 0
    peak = 0.0
    counted = 0
    for entry in entries:
        filesystem = entry.get("filesystem") or ""
        if filesystem in seen:
            entry["included_in_summary"] = False
            entry["note"] = "Повтор того же устройства, в сумме не учитывается"
            continue
        if filesystem:
            seen.add(filesystem)
        if entry.get("inodes_total") is None:
            entry["included_in_summary"] = False
            continue
        entry["included_in_summary"] = True
        counted += 1
        total += int(entry["inodes_total"])
        used += int(entry["inodes_used"])
        free += int(entry["inodes_free"])
        peak = max(peak, float(entry["percent"]))
    percent = calc_percent(used, total) if counted else 0.0
    return {
        "inodes_total": total,
        "inodes_used": used,
        "inodes_free": free,
        "percent": percent,
        "peak_percent": peak if counted else percent,
        "status": classify(percent),
        "alert_status": classify(peak if counted else percent),
        "readable_count": counted,
    }


def _unsupported(message: str) -> dict:
    return {
        "ok": True,
        "supported": False,
        "demo": False,
        "illustrative": False,
        "banner": None,
        "message": message,
        "summary": None,
        "entries": [],
    }


def _supported_payload(entries: list[dict]) -> dict:
    summary = _summarize(entries)
    return {
        "ok": True,
        "supported": True,
        "demo": False,
        "illustrative": False,
        "banner": None,
        "message": None,
        "summary": summary,
        "entries": entries,
    }


def collect_inodes() -> dict:
    try:
        completed = subprocess.run(
            ["df", "-i"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=DF_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        return _unsupported(
            "Команда df не найдена. Показатели inode недоступны в этом окружении. "
            "На Linux обычно есть df -i; на Windows модуль показывает это уведомление."
        )
    except subprocess.TimeoutExpired:
        return _unsupported("Команда df -i не завершилась вовремя. Показатели inode не получены.")
    except OSError:
        return _unsupported("Не удалось запустить df -i. Показатели inode недоступны.")

    stdout = completed.stdout or ""
    if completed.returncode != 0 and not stdout.strip():
        return _unsupported(
            "Команда df -i завершилась с ошибкой. На этой ОС показатели inode могут быть недоступны."
        )
    try:
        entries = parse_df_i_output(stdout)
    except UnknownDfFormat:
        return _unsupported(
            "Команда df -i выполнилась, но формат вывода не поддерживается "
            "(ожидается таблица Linux с колонками Inodes и IUse% или таблица macOS с %iused). "
            "Нули вместо данных не подставляются."
        )
    if not entries:
        return _unsupported("df -i не вернул ни одного раздела с inode.")
    return _supported_payload(entries)


def _paint_inode(entry: dict, percent: float) -> None:
    total = int(entry.get("inodes_total") or 0)
    if total <= 0:
        return
    used = int(round(total * percent / 100))
    if used > total:
        used = total
    entry["inodes_used"] = used
    entry["inodes_free"] = total - used
    entry["percent"] = percent
    entry["status"] = classify(percent)


def apply_demo_inodes(payload: dict) -> dict:
    """Копия ответа с демонстрационным процентом. Исходный словарь не меняется."""
    cloned = copy.deepcopy(payload)
    cloned["demo"] = True
    cloned["banner"] = DEMO_BANNER
    usable = [
        entry
        for entry in cloned.get("entries") or []
        if int(entry.get("inodes_total") or 0) > 0
    ]
    if not cloned.get("supported") or not usable:
        total = 100_000
        used = int(round(total * DEMO_INODE_PERCENT / 100))
        entry = _entry("demo", "(демонстрация)", total, used, total - used)
        entry["percent"] = DEMO_INODE_PERCENT
        entry["status"] = classify(DEMO_INODE_PERCENT)
        entry["note"] = "Условные данные для демонстрации интерфейса"
        cloned["entries"] = [entry]
        cloned["supported"] = True
        cloned["illustrative"] = True
        summary = _summarize(cloned["entries"])
        summary["percent"] = DEMO_INODE_PERCENT
        summary["peak_percent"] = DEMO_INODE_PERCENT
        summary["status"] = "critical"
        summary["alert_status"] = "critical"
        cloned["summary"] = summary
        cloned["message"] = "Демонстрационные данные inode. Это не реальное состояние диска."
        return cloned

    for entry in cloned["entries"]:
        _paint_inode(entry, DEMO_INODE_PERCENT)
    summary = _summarize(cloned["entries"])
    summary["percent"] = DEMO_INODE_PERCENT
    summary["peak_percent"] = DEMO_INODE_PERCENT
    summary["status"] = "critical"
    summary["alert_status"] = "critical"
    cloned["summary"] = summary
    cloned["illustrative"] = False
    cloned["message"] = "Демонстрационные данные inode. Это не реальное состояние диска."
    return cloned
