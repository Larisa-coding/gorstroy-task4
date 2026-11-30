const SVG_NS = "http://www.w3.org/2000/svg";

const STATUS_TEXT = {
  normal: "Норма",
  warning: "Внимание",
  critical: "Критично",
};

const SOURCE_TEXT = {
  real: "Реальные",
  demo: "Демонстрация",
};

const el = (tag, attrs = {}, children = []) => {
  const node = document.createElement(tag);
  Object.entries(attrs).forEach(([key, value]) => {
    if (value === null || value === undefined || value === false) {
      return;
    }
    if (key === "class") {
      node.className = value;
    } else if (key === "text") {
      node.textContent = String(value);
    } else {
      node.setAttribute(key, String(value));
    }
  });
  children.flat().forEach((child) => {
    if (child) {
      node.append(child);
    }
  });
  return node;
};

const statusClass = (status) => {
  if (status === "critical") return "is-critical";
  if (status === "warning") return "is-warning";
  return "is-normal";
};

const formatPercent = (value) => {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return `${number.toFixed(1).replace(".", ",")}%`;
};

const formatCount = (value) => {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return new Intl.NumberFormat("ru-RU").format(number);
};

const formatThreshold = (value) => {
  const number = Number(value);
  if (!Number.isFinite(number)) return String(value);
  if (Number.isInteger(number)) return String(number);
  const text = number.toFixed(1);
  return text.endsWith(".0") ? text.slice(0, -2) : text.replace(".", ",");
};

const formatTime = (iso) => {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso);
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone: "Asia/Irkutsk",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
};

const isDemo = () => document.getElementById("demo-toggle").checked;

const api = async (path, { method = "GET", json } = {}) => {
  const target = new URL(path, window.location.origin);
  if (method === "GET" && isDemo() && (path === "/api/disks" || path === "/api/inodes")) {
    target.searchParams.set("demo", "true");
  }
  const options = {
    method,
    headers: { Accept: "application/json" },
  };
  if (json !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(json);
  }
  let response;
  try {
    response = await fetch(target, options);
  } catch (error) {
    throw new Error("Нет связи с локальным сервером DiskGuard");
  }
  let payload = null;
  try {
    payload = await response.json();
  } catch (error) {
    payload = null;
  }
  if (!response.ok || !payload || payload.ok === false) {
    const message = payload && payload.error && payload.error.message
      ? payload.error.message
      : `Ошибка ${response.status}`;
    throw new Error(message);
  }
  return payload;
};

const alertNode = (text, className) => el("p", { class: `alert ${className}`, text, role: "status" });

const showAlertError = (message) => {
  const mount = document.getElementById("alerts");
  mount.replaceChildren(alertNode(message, "alert-error"));
};

const meter = (percent, status) => {
  const wrap = el("div", { class: "meter", "aria-hidden": "true" });
  const width = Math.max(0, Math.min(100, Number(percent) || 0));
  const bar = el("span", { class: `meter-bar ${statusClass(status)}` });
  bar.style.width = `${width}%`;
  wrap.append(bar);
  return wrap;
};

const emptyRow = (colspan, text) => {
  const row = el("tr");
  row.append(el("td", { class: "empty", colspan: String(colspan), text }));
  return row;
};

const renderLegend = (thresholds) => {
  if (!thresholds) return;
  const warning = formatThreshold(thresholds.warning);
  const critical = formatThreshold(thresholds.critical);
  document.getElementById("legend").textContent =
    `Зелёный — ниже ${warning}%, оранжевый — ${warning}–${critical}%, красный — выше ${critical}%.`;
};

const renderAlerts = (disk) => {
  const mount = document.getElementById("alerts");
  mount.replaceChildren();
  if (!disk) return;
  if (disk.banner) {
    mount.append(alertNode(disk.banner, "alert-demo"));
  }
  const lines = (disk.diagnosis && disk.diagnosis.alerts) || [];
  lines.forEach((line) => {
    const level = line.level || "info";
    const kind = level === "info" ? "alert-info" : `alert-${level}`;
    mount.append(alertNode(line.text, kind));
  });
  if (typeof disk.history_saved === "number") {
    const note = disk.demo
      ? `В историю записаны реальные измерения по разделам: ${disk.history_saved}. Демонстрационные проценты в базу не попадают.`
      : `В историю записано разделов: ${disk.history_saved}.`;
    mount.append(alertNode(note, "alert-info"));
  }
};

const renderCards = (summary) => {
  const mount = document.getElementById("summary-cards");
  mount.replaceChildren();
  if (!summary) {
    mount.append(el("p", { class: "hint", text: "Нет сводки по дискам." }));
    return;
  }
  const freeHint = () => {
    const total = Number(summary.total_bytes) || 0;
    const free = Number(summary.free_bytes) || 0;
    const available = Number(summary.available_bytes);
    if (summary.illustrative_totals) {
      return "Условный объём: реальные разделы прочитать не удалось";
    }
    if (Number.isFinite(available) && total > 0 && Math.abs(free - available) / total > 0.01) {
      return `Доступно процессам: ${summary.available_human}`;
    }
    return "Общий объём минус использовано";
  };
  const cards = [
    ["Общий объём", summary.total_human, "Сумма успешно прочитанных разделов", ""],
    ["Использовано", summary.used_human, "Занятые байты", ""],
    ["Свободно", summary.free_human, freeHint(), ""],
    ["Процент заполнения", formatPercent(summary.percent), "По сумме байтов", statusClass(summary.status)],
  ];
  cards.forEach(([label, value, hint, tone]) => {
    mount.append(el("article", { class: `card ${tone}`.trim() }, [
      el("p", { class: "card-label", text: label }),
      el("p", { class: "card-value", text: value || "—" }),
      el("p", { class: "card-hint", text: hint }),
    ]));
  });
};

const renderGauge = (summary) => {
  const mount = document.getElementById("gauge");
  mount.replaceChildren();
  if (!summary) return;
  const status = summary.status || "normal";
  const percent = Number(summary.percent) || 0;
  const clamped = Math.max(0, Math.min(100, percent));
  const radius = 54;
  const circ = 2 * Math.PI * radius;
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 140 140");
  svg.setAttribute("class", "gauge-svg");
  svg.setAttribute("aria-hidden", "true");
  const makeCircle = (className) => {
    const circle = document.createElementNS(SVG_NS, "circle");
    circle.setAttribute("cx", "70");
    circle.setAttribute("cy", "70");
    circle.setAttribute("r", String(radius));
    circle.setAttribute("class", className);
    return circle;
  };
  const value = makeCircle("gauge-value");
  const filled = (clamped / 100) * circ;
  value.style.strokeDasharray = `${filled} ${circ}`;
  value.setAttribute("stroke-linecap", clamped > 0 ? "round" : "butt");
  svg.append(makeCircle("gauge-track"), value);
  const label = el("div", { class: "gauge-label" }, [
    el("span", { class: "gauge-percent", text: formatPercent(summary.percent) }),
    el("span", { class: "gauge-caption", text: "заполнение" }),
  ]);
  const gauge = el("div", { class: `gauge ${statusClass(status)}` }, [svg, label]);
  mount.append(gauge, el("p", { class: "gauge-status", text: STATUS_TEXT[status] || status }));
};

const renderPartitions = (partitions) => {
  const body = document.getElementById("partitions-body");
  body.replaceChildren();
  if (!partitions || !partitions.length) {
    body.append(emptyRow(6, "Разделы не получены."));
    return;
  }
  partitions.forEach((part) => {
    const name = el("td");
    name.append(el("div", { class: "device", text: part.device || "—" }));
    if (part.fstype) name.append(el("div", { class: "muted", text: part.fstype }));
    if (part.note) name.append(el("div", { class: "muted", text: part.note }));
    if (part.error) name.append(el("div", { class: "error-text", text: part.error }));
    const percentCell = el("td");
    if (part.error || part.percent === null || part.percent === undefined) {
      percentCell.append(el("span", { class: "error-text", text: "недоступен" }));
    } else {
      percentCell.append(el("span", { class: `pill ${statusClass(part.status)}`, text: formatPercent(part.percent) }));
      percentCell.append(meter(part.percent, part.status));
    }
    body.append(el("tr", {}, [
      name,
      el("td", { text: part.mountpoint || "—" }),
      el("td", { class: "num", text: part.total_human || "—" }),
      el("td", { class: "num", text: part.used_human || "—" }),
      el("td", { class: "num", text: part.free_human || "—" }),
      percentCell,
    ]));
  });
};

const causeBadge = (cause) => {
  if (cause.measurable === false) return "Не измеряется";
  if (cause.active) return "Совпадает с показателями";
  return "Не подтверждено";
};

const renderDiagnosis = (diagnosis) => {
  if (!diagnosis) return;
  const enospc = diagnosis.enospc || {};
  if (enospc.title) document.getElementById("enospc-title").textContent = enospc.title;
  if (enospc.description) document.getElementById("enospc-description").textContent = enospc.description;
  if (enospc.note) document.getElementById("enospc-note").textContent = enospc.note;
  const causes = document.getElementById("causes");
  causes.replaceChildren();
  (diagnosis.causes || []).forEach((cause) => {
    const tone = cause.measurable === false ? "is-unknown" : (cause.active ? "is-active" : "is-idle");
    causes.append(el("article", { class: `cause ${tone}` }, [
      el("h3", { text: cause.title }),
      el("p", { text: cause.detail }),
      el("span", { class: "badge", text: causeBadge(cause) }),
    ]));
  });
  const list = document.getElementById("recommendations");
  list.replaceChildren();
  (diagnosis.recommendations || []).forEach((item) => {
    list.append(el("li", { text: item }));
  });
  if (diagnosis.safety_notice) {
    document.getElementById("safety").textContent = diagnosis.safety_notice;
  }
};

const renderProof = (disk) => {
  const node = document.getElementById("server-proof");
  if (!node || !disk || !disk.summary) return;
  const part = (disk.partitions || []).find((row) => row.included_in_summary) || null;
  const device = part && part.device ? ` на ${part.device}` : "";
  const mount = part && part.mountpoint ? ` (${part.mountpoint})` : "";
  const when = disk.checked_at ? `${formatTime(disk.checked_at)} (Иркутск)` : "только что";
  const source = disk.demo
    ? "демонстрационные данные, диск и история не подменяются"
    : "реальные измерения, не статика";
  node.textContent = `Сервер ответил ${when}. Источник: ${source}. Заполнение ${formatPercent(disk.summary.percent)}${device}${mount}.`;
};

const renderDisks = (disk) => {
  const pill = document.getElementById("demo-pill");
  if (disk.demo) pill.hidden = false;
  else pill.hidden = true;
  renderProof(disk);
  renderLegend(disk.thresholds);
  renderAlerts(disk);
  renderCards(disk.summary);
  renderGauge(disk.summary);
  renderPartitions(disk.partitions);
  renderDiagnosis(disk.diagnosis);
};

const renderInodes = (data) => {
  const proof = document.getElementById("server-inode");
  if (proof) {
    if (data.supported && data.entries && data.entries.length && !data.demo) {
      const entry = data.entries[0];
      proof.textContent = `Inode ${entry.filesystem || "—"} ${entry.mountpoint || ""}: ${formatPercent(entry.percent)} (df -i).`;
    } else if (data.demo) {
      proof.textContent = "Inode на экране — демонстрационные. Команда df -i диск не меняет.";
    }
  }
  const mount = document.getElementById("inode-panel");
  mount.replaceChildren();
  if (data.demo && data.banner) {
    mount.append(alertNode(data.banner, "alert-demo"));
  }
  if (!data.supported) {
    mount.append(el("p", { class: "notice", text: data.message || "Показатели inode недоступны в этой ОС." }));
    return;
  }
  const summary = data.summary || {};
  const tone = statusClass(summary.alert_status || summary.status);
  const stats = [
    ["Всего", formatCount(summary.inodes_total)],
    ["Использовано", formatCount(summary.inodes_used)],
    ["Свободно", formatCount(summary.inodes_free)],
    ["Процент", formatPercent(summary.percent)],
  ];
  const grid = el("div", { class: "inode-grid" });
  stats.forEach(([label, value], index) => {
    const card = el("article", { class: `inode-stat ${index === 3 ? tone : ""}`.trim() }, [
      el("span", { class: "card-label", text: label }),
      el("strong", { text: value }),
    ]);
    grid.append(card);
  });
  mount.append(grid);
  if (data.illustrative && data.message) {
    mount.append(el("p", { class: "hint", text: data.message }));
  } else if (
    summary.peak_percent !== undefined &&
    Number(summary.peak_percent) > Number(summary.percent)
  ) {
    mount.append(el("p", {
      class: "hint",
      text: `Максимум по отдельному разделу: ${formatPercent(summary.peak_percent)}.`,
    }));
  }
  const table = el("table", { class: "data" });
  const head = el("tr", {}, [
    el("th", { scope: "col", text: "Файловая система" }),
    el("th", { scope: "col", text: "Точка монтирования" }),
    el("th", { scope: "col", text: "Всего" }),
    el("th", { scope: "col", text: "Использовано" }),
    el("th", { scope: "col", text: "Свободно" }),
    el("th", { scope: "col", text: "Процент" }),
  ]);
  table.append(el("thead", {}, [head]));
  const body = el("tbody");
  (data.entries || []).forEach((entry) => {
    body.append(el("tr", {}, [
      el("td", { text: entry.filesystem || "—" }),
      el("td", { text: entry.mountpoint || "—" }),
      el("td", { class: "num", text: formatCount(entry.inodes_total) }),
      el("td", { class: "num", text: formatCount(entry.inodes_used) }),
      el("td", { class: "num", text: formatCount(entry.inodes_free) }),
      el("td", {}, [
        el("span", { class: `pill ${statusClass(entry.status)}`, text: formatPercent(entry.percent) }),
      ]),
    ]));
  });
  if (!data.entries || !data.entries.length) {
    body.append(emptyRow(6, "Строк inode нет."));
  }
  table.append(body);
  mount.append(el("div", { class: "table-wrap" }, [table]));
};

const renderFiles = (data) => {
  const message = document.getElementById("scan-message");
  const body = document.getElementById("files-body");
  const bits = [];
  if (data.message) bits.push(data.message);
  bits.push(`Просмотрено записей: ${formatCount(data.files_seen)}.`);
  if (data.depth_limited) bits.push(`Глубина ограничена значением ${data.max_depth}.`);
  if (data.skipped_errors) bits.push(`Пропущено недоступных путей: ${formatCount(data.skipped_errors)}.`);
  message.textContent = bits.join(" ");
  body.replaceChildren();
  if (!data.files || !data.files.length) {
    body.append(emptyRow(4, "Крупные файлы не найдены."));
    return;
  }
  data.files.forEach((file) => {
    const pathCell = el("td", { class: "path", text: file.path, title: file.path });
    body.append(el("tr", {}, [
      el("td", { text: file.name }),
      pathCell,
      el("td", { class: "num", text: file.size_human }),
      el("td", { text: formatTime(file.mtime_iso) }),
    ]));
  });
};

const renderHistory = (items) => {
  const body = document.getElementById("history-body");
  body.replaceChildren();
  if (!items || !items.length) {
    body.append(emptyRow(7, "Проверок ещё не было. Нажмите «Проверить сейчас», чтобы записать состояние разделов."));
    return;
  }
  items.forEach((item) => {
    const name = el("td");
    name.append(el("div", { class: "device", text: item.disk_name || "—" }));
    if (item.mountpoint) name.append(el("div", { class: "muted", text: item.mountpoint }));
    body.append(el("tr", {}, [
      el("td", { text: formatTime(item.created_at) }),
      name,
      el("td", { class: "num", text: item.total_human || "—" }),
      el("td", { class: "num", text: item.free_human || "—" }),
      el("td", {}, [el("span", { class: `pill ${statusClass(item.status)}`, text: formatPercent(item.percent) })]),
      el("td", { text: STATUS_TEXT[item.status] || item.status || "—" }),
      el("td", { text: SOURCE_TEXT[item.source] || item.source || "—" }),
    ].filter(Boolean)));
  });
};

const loadDisks = async () => {
  const data = await api("/api/disks");
  renderDisks(data);
};

const loadInodes = async () => {
  const data = await api("/api/inodes");
  renderInodes(data);
};

const loadHistory = async () => {
  const data = await api("/api/history");
  renderHistory(data.items || []);
};

const setBusy = (button, busy, label) => {
  button.disabled = busy;
  button.textContent = label;
};

const handleCheck = async () => {
  const button = document.getElementById("check-btn");
  setBusy(button, true, "Проверка...");
  try {
    const data = await api("/api/check", { method: "POST", json: { demo: isDemo() } });
    renderDisks(data);
    await loadHistory();
    await loadInodes();
  } catch (error) {
    showAlertError(error.message || "Проверка не выполнена");
  } finally {
    setBusy(button, false, "Проверить сейчас");
  }
};

const handleScan = async (event) => {
  event.preventDefault();
  const button = document.getElementById("scan-btn");
  const path = document.getElementById("scan-path").value.trim();
  const depthRaw = document.getElementById("scan-depth").value;
  setBusy(button, true, "Поиск...");
  document.getElementById("scan-message").textContent = "Просмотр метаданных…";
  try {
    const data = await api("/api/scan", {
      method: "POST",
      json: { path, max_depth: depthRaw === "" ? 6 : Number(depthRaw) },
    });
    renderFiles(data);
  } catch (error) {
    document.getElementById("scan-message").textContent = error.message || "Каталог не просмотрен";
    document.getElementById("files-body").replaceChildren(emptyRow(4, "Список не построен."));
  } finally {
    setBusy(button, false, "Найти крупные файлы");
  }
};

const handleClearHistory = async () => {
  const approved = window.confirm(
    "Очистить историю диагностики? Будут удалены только записи локальной базы. Файлы на диске не изменятся."
  );
  if (!approved) return;
  const button = document.getElementById("clear-history");
  setBusy(button, true, "Очистка...");
  try {
    await api("/api/history", { method: "DELETE" });
    await loadHistory();
  } catch (error) {
    showAlertError(error.message || "Историю очистить не удалось");
  } finally {
    setBusy(button, false, "Очистить историю");
  }
};

const handleDemoChange = async () => {
  const toggle = document.getElementById("demo-toggle");
  toggle.setAttribute("aria-pressed", toggle.checked ? "true" : "false");
  try {
    await Promise.all([loadDisks(), loadInodes()]);
  } catch (error) {
    showAlertError(error.message || "Не удалось обновить демонстрационные данные");
  }
};

const handleReady = () => {
  const pathInput = document.getElementById("scan-path");
  pathInput.value = document.body.dataset.defaultPath || "/tmp";
  document.getElementById("demo-toggle").addEventListener("change", handleDemoChange);
  document.getElementById("check-btn").addEventListener("click", handleCheck);
  document.getElementById("scan-form").addEventListener("submit", handleScan);
  document.getElementById("clear-history").addEventListener("click", handleClearHistory);
  document.getElementById("files-body").append(emptyRow(4, "Поиск ещё не запускался."));
  document.getElementById("partitions-body").append(emptyRow(6, "Загрузка разделов…"));
  document.getElementById("history-body").append(emptyRow(7, "Загрузка истории…"));
  Promise.all([
    loadDisks().catch((error) => showAlertError(error.message || "Диски не прочитаны")),
    loadInodes().catch((error) => {
      document.getElementById("inode-panel").replaceChildren(
        el("p", { class: "notice", text: error.message || "Inode не прочитаны" })
      );
    }),
    loadHistory().catch((error) => {
      document.getElementById("history-body").replaceChildren(
        emptyRow(7, error.message || "История не прочитана")
      );
    }),
  ]);
};

document.addEventListener("DOMContentLoaded", handleReady);
