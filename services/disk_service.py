"""Снимок разделов через psutil. Диск не изменяется."""

from __future__ import annotations

import copy

import psutil

from config import (
    CRITICAL_PERCENT,
    DEMO_DISK_PERCENT,
    DEMO_FALLBACK_TOTAL,
    DEMO_INODE_PERCENT,
    WARNING_PERCENT,
)
from database.db import save_disk_history, utc_now
from services.diagnostic_service import (
    DEMO_BANNER,
    build_findings,
    calc_free,
    calc_percent,
    classify,
    human_bytes,
)
from services.inode_service import collect_inodes


def _empty_partition(device: str, mountpoint: str, fstype: str) -> dict:
    return {
        "device": device or mountpoint or "раздел",
        "mountpoint": mountpoint,
        "fstype": fstype,
        "total_bytes": None,
        "used_bytes": None,
        "free_bytes": None,
        "available_bytes": None,
        "percent": None,
        "status": None,
        "total_human": "—",
        "used_human": "—",
        "free_human": "—",
        "available_human": "—",
        "error": None,
        "included_in_summary": False,
        "note": None,
    }


def _paint_bytes(row: dict, total: int, used: int, available: int) -> None:
    free = calc_free(total, used)
    percent = calc_percent(used, total)
    row.update(
        {
            "total_bytes": total,
            "used_bytes": used,
            "free_bytes": free,
            "available_bytes": available,
            "percent": percent,
            "status": classify(percent),
            "total_human": human_bytes(total),
            "used_human": human_bytes(used),
            "free_human": human_bytes(free),
            "available_human": human_bytes(max(available, 0)),
            "error": None,
        }
    )


def _summarize(partitions: list[dict]) -> dict:
    total = used = free = available = 0
    readable = 0
    peak = 0.0
    for row in partitions:
        if not row.get("included_in_summary"):
            continue
        readable += 1
        total += int(row["total_bytes"])
        used += int(row["used_bytes"])
        free += int(row["free_bytes"])
        available += int(row["available_bytes"] or 0)
        if row.get("percent") is not None:
            peak = max(peak, float(row["percent"]))
    percent = calc_percent(used, total) if total else 0.0
    return {
        "total_bytes": total,
        "used_bytes": used,
        "free_bytes": free,
        "available_bytes": available,
        "percent": percent,
        "peak_percent": peak if readable else percent,
        "status": classify(percent),
        "readable_count": readable,
        "total_human": human_bytes(total),
        "used_human": human_bytes(used),
        "free_human": human_bytes(free),
        "available_human": human_bytes(available),
    }


def collect_disk_report() -> dict:
    partitions: list[dict] = []
    read_errors = 0
    try:
        raw_parts = list(psutil.disk_partitions(all=False))
    except Exception:
        raw_parts = []
        read_errors += 1

    seen_devices: set[str] = set()
    for part in raw_parts:
        device = getattr(part, "device", "") or ""
        mountpoint = getattr(part, "mountpoint", "") or ""
        fstype = getattr(part, "fstype", "") or ""
        duplicate = bool(device) and device in seen_devices
        row = _empty_partition(device, mountpoint, fstype)
        try:
            usage = psutil.disk_usage(mountpoint)
        except (PermissionError, OSError):
            row["error"] = "Раздел недоступен для чтения"
            read_errors += 1
            partitions.append(row)
            continue
        except Exception:
            row["error"] = "Раздел недоступен для чтения"
            read_errors += 1
            partitions.append(row)
            continue
        try:
            _paint_bytes(row, int(usage.total), int(usage.used), int(usage.free))
        except (ValueError, TypeError):
            row["error"] = "Раздел недоступен для чтения"
            read_errors += 1
            partitions.append(row)
            continue
        if duplicate:
            row["note"] = "То же устройство уже учтено в сводке"
        elif int(row["total_bytes"] or 0) <= 0:
            row["note"] = "Нулевой объём, в сводке не учитывается"
        else:
            row["included_in_summary"] = True
            if device:
                seen_devices.add(device)
        partitions.append(row)

    summary = _summarize(partitions)
    return {
        "ok": True,
        "demo": False,
        "source": "real",
        "banner": None,
        "read_error": summary["readable_count"] == 0,
        "read_errors": read_errors,
        "thresholds": {"warning": WARNING_PERCENT, "critical": CRITICAL_PERCENT},
        "summary": summary,
        "partitions": partitions,
    }


def _paint_demo_row(row: dict, percent: float) -> None:
    total = int(row["total_bytes"])
    used = int(round(total * percent / 100))
    if used > total:
        used = total
    available = total - used
    _paint_bytes(row, total, used, available)
    row["percent"] = percent
    row["status"] = classify(percent)


def _summary_shell(total: int, used: int, free: int, percent: float, illustrative: bool) -> dict:
    return {
        "total_bytes": total,
        "used_bytes": used,
        "free_bytes": free,
        "available_bytes": free,
        "percent": percent,
        "peak_percent": percent,
        "status": classify(percent),
        "readable_count": 0 if illustrative else 1,
        "illustrative_totals": illustrative,
        "total_human": human_bytes(total),
        "used_human": human_bytes(used),
        "free_human": human_bytes(free),
        "available_human": human_bytes(free),
    }


def apply_demo_disk(report: dict) -> dict:
    """Возвращает копию снимка с критическим процентом. Исходный отчёт не меняется."""
    cloned = copy.deepcopy(report)
    painted = False
    for row in cloned.get("partitions", []):
        if row.get("error") or not row.get("total_bytes"):
            continue
        _paint_demo_row(row, DEMO_DISK_PERCENT)
        painted = True
    if painted:
        summary = _summarize(cloned["partitions"])
        summary["percent"] = DEMO_DISK_PERCENT
        summary["peak_percent"] = DEMO_DISK_PERCENT
        summary["status"] = "critical"
        summary["illustrative_totals"] = False
        summary["total_human"] = human_bytes(summary["total_bytes"])
        summary["used_human"] = human_bytes(summary["used_bytes"])
        summary["free_human"] = human_bytes(summary["free_bytes"])
        summary["available_human"] = human_bytes(summary["available_bytes"])
        cloned["summary"] = summary
    else:
        total = DEMO_FALLBACK_TOTAL
        used = int(round(total * DEMO_DISK_PERCENT / 100))
        cloned["summary"] = _summary_shell(total, used, total - used, DEMO_DISK_PERCENT, True)
    cloned["demo"] = True
    cloned["source"] = "demo"
    cloned["banner"] = DEMO_BANNER
    return cloned


def _inode_signal(inode: dict, demo: bool) -> tuple[bool, float | None]:
    if demo:
        return True, DEMO_INODE_PERCENT
    summary = inode.get("summary") if isinstance(inode, dict) else None
    if not inode.get("supported") or not isinstance(summary, dict):
        return False, None
    peak = summary.get("peak_percent", summary.get("percent"))
    if peak is None:
        return False, None
    return True, float(peak)


def present_disk_report(report: dict, inode: dict, demo: bool) -> dict:
    view = apply_demo_disk(report) if demo else copy.deepcopy(report)
    known, inode_percent = _inode_signal(inode, demo)
    summary = view["summary"]
    findings = build_findings(
        float(summary["percent"]),
        inode_percent,
        known,
        peak_disk_percent=float(summary.get("peak_percent", summary["percent"])),
    )
    if findings["disk_status"] != findings["summary_status"]:
        hot = [
            part
            for part in view["partitions"]
            if part.get("included_in_summary") and part.get("status") == findings["disk_status"]
        ]
        if hot:
            names = ", ".join(
                (part.get("mountpoint") or part.get("device") or "раздел") for part in hot
            )
            for alert in findings["alerts"]:
                if alert.get("level") == "info" and str(alert.get("text", "")).startswith("Сводное заполнение"):
                    alert["text"] = f"{alert['text']} Разделы: {names}."
                    break
    if view.get("read_error") and not demo:
        findings["alerts"].insert(
            0,
            {
                "level": "warning",
                "text": "Не удалось прочитать ни один раздел. Недоступные разделы пропущены, страница продолжает работать.",
            },
        )
        if findings["level"] == "normal":
            findings["level"] = "warning"
    view["diagnosis"] = findings
    view["message"] = findings["alerts"][0]["text"] if findings["alerts"] else ""
    view["alert_level"] = findings["level"]
    view["demo"] = bool(demo)
    view["source"] = "demo" if demo else "real"
    view["banner"] = DEMO_BANNER if demo else None
    view["checked_at"] = utc_now()
    view["ok"] = True
    view["thresholds"] = {"warning": WARNING_PERCENT, "critical": CRITICAL_PERCENT}
    return view


def load_disk_view(demo: bool = False) -> dict:
    report = collect_disk_report()
    inode = collect_inodes()
    return present_disk_report(report, inode, demo)


def run_check(db_path: str, demo: bool = False) -> dict:
    """Пишет в историю фактические разделы, даже если ответ запрошен в demo."""
    report = collect_disk_report()
    saved = save_disk_history(db_path, report, source="real")
    inode = collect_inodes()
    payload = present_disk_report(report, inode, demo)
    payload["history_saved"] = saved
    payload["history_source"] = "real"
    return payload
