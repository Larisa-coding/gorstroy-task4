"""Пороги, тексты и сопоставление состояния с причинами ENOSPC."""

from __future__ import annotations

from config import CRITICAL_PERCENT, WARNING_PERCENT

SAFETY_NOTICE = (
    "Перед удалением или перемещением любых данных необходимо проверить их назначение, "
    "наличие резервных копий и получить согласование ответственного специалиста"
)

ENOSPC_TITLE = "ENOSPC: No space left on device"
ENOSPC_DESCRIPTION = (
    "На устройстве недостаточно свободного пространства для записи данных. "
    "Это может препятствовать загрузке документов и нормальной работе приложения"
)
ENOSPC_NOTE = (
    "ENOSPC не всегда вызван заполнением диска по байтам. Та же ошибка возникает, "
    "когда заканчиваются inode и когда исчерпана квота пользователя или группы, "
    "даже если по байтам место ещё есть. На ext-файловых системах часть блоков "
    "бывает зарезервирована для root: запись от обычного процесса может получить "
    "ENOSPC раньше, чем общий процент достигнет 100."
)

DEMO_BANNER = "Показаны демонстрационные данные. Это не реальное состояние диска."

STATUS_RANK = {"normal": 0, "warning": 1, "critical": 2}

DISK_RECOMMENDATIONS = [
    "Проверить крупные файлы в выбранном каталоге и сверить, нужны ли они в работе.",
    "Проверить временные файлы.",
    "Проверить рост журналов и ротацию.",
    "Проверить старые резервные копии, лежащие на том же диске.",
    "Оценить увеличение диска, если объём рабочих данных вырос.",
]

INODE_RECOMMENDATIONS = [
    "Проверить каталоги с большим количеством мелких файлов.",
    "Проверить временные каталоги, где службы создают множество файлов.",
    "Определить источник накопления: приложение, обмен или пользовательская выгрузка.",
]


def format_threshold(value: float) -> str:
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:.1f}".rstrip("0").rstrip(".")


def format_percent_ru(value: float) -> str:
    text = f"{float(value):.1f}"
    if text.endswith(".0"):
        text = text[:-2]
    return text.replace(".", ",")


def calc_free(total: int, used: int) -> int:
    """Свободно = общий объём − использовано. Отрицательные значения недопустимы."""
    if total < 0 or used < 0:
        raise ValueError("Объём не может быть отрицательным")
    return max(total - used, 0)


def calc_percent(used: int, total: int) -> float:
    """Процент заполнения 0–100 с одним знаком после запятой."""
    if used < 0 or total < 0:
        raise ValueError("Объём не может быть отрицательным")
    if total <= 0:
        return 0.0
    ratio = min(used, total) / total * 100
    return round(ratio, 1)


def classify(
    percent: float,
    warning: float | None = None,
    critical: float | None = None,
) -> str:
    low = WARNING_PERCENT if warning is None else float(warning)
    high = CRITICAL_PERCENT if critical is None else float(critical)
    if percent > high:
        return "critical"
    if percent >= low:
        return "warning"
    return "normal"


def status_message(status: str) -> str:
    warning = format_threshold(WARNING_PERCENT)
    if status == "critical":
        return "Критическое заполнение диска! Необходимо срочно проверить файловую систему"
    if status == "warning":
        return (
            f"Внимание! Использование диска превышает {warning}%. "
            "Рекомендуется провести диагностику"
        )
    return "Дисковое пространство в норме"


def worst_status(*statuses: str | None) -> str:
    current = "normal"
    for status in statuses:
        if status in STATUS_RANK and STATUS_RANK[status] > STATUS_RANK[current]:
            current = status
    return current


def human_bytes(value: int | None) -> str:
    if value is None:
        return "—"
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "—"
    if size < 0:
        size = 0
    units = ("Б", "КБ", "МБ", "ГБ", "ТБ", "ПБ")
    for unit in units:
        if size < 1024 or unit == units[-1]:
            if unit == "Б":
                return f"{int(size)} Б"
            rounded = f"{size:.1f}".replace(".", ",")
            return f"{rounded} {unit}"
        size /= 1024
    return f"{int(value)} Б"


def _cause(
    cause_id: str,
    title: str,
    detail: str,
    active: bool,
    measurable: bool = True,
) -> dict:
    return {
        "id": cause_id,
        "title": title,
        "detail": detail,
        "active": active,
        "measurable": measurable,
    }


def build_findings(
    disk_percent: float,
    inode_percent: float | None,
    inode_known: bool,
    peak_disk_percent: float | None = None,
) -> dict:
    """Сопоставляет фактические проценты с причинами и рекомендациями.

    disk_percent — сводка по байтам (карточки).
    peak_disk_percent — худший успешно прочитанный раздел.
    """
    summary_status = classify(disk_percent)
    peak = disk_percent if peak_disk_percent is None else max(disk_percent, peak_disk_percent)
    peak_status = classify(peak)
    disk_status = worst_status(summary_status, peak_status)
    inode_status = classify(inode_percent) if inode_known and inode_percent is not None else None

    disk_pressure = disk_status in {"warning", "critical"}
    inode_pressure = inode_status in {"warning", "critical"}
    warning_label = format_threshold(WARNING_PERCENT)
    critical_label = format_threshold(CRITICAL_PERCENT)
    disk_label = format_percent_ru(peak)
    summary_label = format_percent_ru(disk_percent)

    if disk_pressure:
        disk_detail = (
            f"Сейчас наиболее заполненный показатель — {disk_label}%. "
            f"Порог предупреждения {warning_label}%, критический уровень — выше {critical_label}%."
        )
    else:
        disk_detail = (
            f"Сейчас заполнение {disk_label}%. Порог {warning_label}% не достигнут, "
            "переполнение по байтам не подтверждается."
        )

    if not inode_known or inode_percent is None:
        inode_detail = (
            "Счётчики inode сейчас недоступны, поэтому эту причину нельзя ни подтвердить, ни исключить."
        )
        inode_measurable = False
        inode_active = False
    elif inode_pressure:
        inode_detail = (
            f"Сейчас занято {format_percent_ru(inode_percent)}% inode. "
            "Новые файлы могут не создаваться даже при свободных байтах."
        )
        inode_measurable = True
        inode_active = True
    else:
        inode_detail = (
            f"Сейчас занято {format_percent_ru(inode_percent)}% inode. "
            f"Порог {warning_label}% не достигнут."
        )
        inode_measurable = True
        inode_active = False

    if disk_pressure or inode_pressure:
        temp_detail = (
            "При таком заполнении временные файлы — частая причина. "
            "Их назначение нужно проверить до любых действий с данными."
        )
        temp_active = True
    else:
        temp_detail = "По текущим процентам временные файлы не упираются в порог."
        temp_active = False

    if disk_pressure:
        logs_detail = "Журналы без ротации часто занимают именно байты раздела."
        backup_detail = "Старые резервные копии на том же диске повторяют объём рабочих данных."
        docs_detail = "Документы, вложения и выгрузки пользователей накапливаются в рабочих каталогах."
    else:
        logs_detail = "Рост журналов сейчас не подтверждается процентом заполнения."
        backup_detail = "Резервные копии сейчас не выглядят причиной порогового заполнения."
        docs_detail = "Пользовательские документы сейчас не выводят диск за порог."

    causes = [
        _cause("disk_full", "Переполнение диска", disk_detail, disk_pressure),
        _cause("inode_full", "Переполнение inode", inode_detail, inode_active, inode_measurable),
        _cause("temp_files", "Временные файлы", temp_detail, temp_active),
        _cause("logs", "Рост журналов", logs_detail, disk_pressure),
        _cause("backups", "Резервные копии", backup_detail, disk_pressure),
        _cause("documents", "Пользовательские документы", docs_detail, disk_pressure),
        _cause(
            "quotas",
            "Квоты пользователя или группы",
            "Квоты этим модулем не измеряются. ENOSPC возможен из-за квоты при свободных байтах и свободных inode.",
            False,
            False,
        ),
    ]

    alerts = [{"level": disk_status, "text": status_message(disk_status)}]
    if disk_status != summary_status:
        alerts.append(
            {
                "level": "info",
                "text": (
                    f"Сводное заполнение {summary_label}%. "
                    "Сообщение выше относится к наиболее заполненному разделу."
                ),
            }
        )
    if inode_status == "warning":
        alerts.append(
            {
                "level": "warning",
                "text": (
                    f"Внимание! Использование inode превышает {warning_label}%. "
                    "Новые файлы могут не создаваться."
                ),
            }
        )
    elif inode_status == "critical":
        alerts.append(
            {
                "level": "critical",
                "text": (
                    "Критическое заполнение inode! Создание файлов может завершаться "
                    "ENOSPC даже при свободных байтах."
                ),
            }
        )
    elif not inode_known:
        alerts.append(
            {
                "level": "info",
                "text": "Данные inode недоступны: переполнение индексных дескрипторов не проверено.",
            }
        )

    recommendations: list[str] = []
    if disk_pressure:
        recommendations.extend(DISK_RECOMMENDATIONS)
    if inode_pressure:
        recommendations.extend(INODE_RECOMMENDATIONS)
    if not disk_pressure and not inode_pressure:
        recommendations.append(
            "По байтам и inode показатели ниже порога предупреждения. "
            "Имеет смысл повторять проверку: место меняется между сеансами."
        )
    if not inode_known:
        recommendations.append(
            "Показатели inode недоступны. Нельзя считать, что запас индексных дескрипторов в норме."
        )
    recommendations.append(
        "Квоты не снимаются этой диагностикой. При ошибке записи и видимом свободном месте их проверяют отдельно."
    )

    return {
        "level": worst_status(disk_status, inode_status),
        "disk_status": disk_status,
        "summary_status": summary_status,
        "inode_status": inode_status,
        "inode_known": inode_known,
        "alerts": alerts,
        "enospc": {
            "title": ENOSPC_TITLE,
            "description": ENOSPC_DESCRIPTION,
            "note": ENOSPC_NOTE,
        },
        "causes": causes,
        "recommendations": recommendations,
        "safety_notice": SAFETY_NOTICE,
    }
