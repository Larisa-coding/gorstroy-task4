"""Пороги и лимиты DiskGuard.

Меняйте числа здесь: логика читает их из этого модуля и не зашита в шаблон.
"""

from __future__ import annotations

# Ниже warning — норма, от warning до critical включительно — внимание,
# строго выше critical — критическое заполнение.
WARNING_PERCENT = 80.0
CRITICAL_PERCENT = 90.0

# Показатели переключателя «Демонстрационные данные». На диск не пишутся.
DEMO_DISK_PERCENT = 96.0
DEMO_INODE_PERCENT = 95.0
DEMO_FALLBACK_TOTAL = 100 * 1024 ** 3

DEFAULT_MAX_DEPTH = 6
MAX_DEPTH_CAP = 12
MAX_SCAN_FILES = 50_000
TOP_FILES = 20

HISTORY_LIMIT = 500
