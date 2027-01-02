// Copyright 2026 C Lombard
// SPDX-License-Identifier: Apache-2.0

// ============================================================
// NOTE: All changes MUST conform to frontend/frontend-design.md.
// Changes to the design document must be approved before implementation.
// ============================================================

// ============================================================
// Chart rendering — Chart.js line chart for raw data
// ============================================================

import { Chart } from "chart.js";
import {
  appState,
  CHART_PALETTE,
  summaryCardsPanel,
  rawDataChartCanvas,
  extractUnit,
  isDateRange,
  fmtNum,
  getNumericColumnNames,
  todayStr,
  getSavedSummaryCardModes,
  saveSummaryCardModes,
  ColumnMeta,
  SummaryCardMode,
} from "./shared";

// ------------------------------------------------------------------
// Chart theme + zoom (v9.7 — #111 dark mode, #112 zoom)
// ------------------------------------------------------------------
function isDarkMode(): boolean {
  return document.body.classList.contains("dark");
}

function chartThemeColors(): { tick: string; grid: string; legend: string; tooltipBg: string; tooltipFg: string } {
  const dark = isDarkMode();
  return dark
    ? { tick: "#cbd5e0", grid: "rgba(203,213,224,0.18)", legend: "#e2e8f0", tooltipBg: "#2d3748", tooltipFg: "#f7fafc" }
    : { tick: "#4a5568", grid: "#e2e8f0", legend: "#1a202c", tooltipBg: "rgba(255,255,255,0.96)", tooltipFg: "#1a202c" };
}

/** Apply theme colors to an existing chart instance (no data change). */
export function applyChartTheme(chart: Chart): void {
  const c = chartThemeColors();
  const opts: any = chart.options;
  if (opts.plugins?.legend?.labels) opts.plugins.legend.labels.color = c.legend;
  if (opts.plugins?.tooltip) {
    opts.plugins.tooltip.backgroundColor = c.tooltipBg;
    opts.plugins.tooltip.titleColor = c.tooltipFg;
    opts.plugins.tooltip.bodyColor = c.tooltipFg;
  }
  const scales: any = opts.scales || {};
  for (const k of Object.keys(scales)) {
    const sc = scales[k];
    if (!sc) continue;
    if (sc.ticks) sc.ticks.color = c.tick;
    if (sc.title) { sc.title.color = c.legend; }
    if (sc.grid) {
      // keep y-left grid a bit stronger than right in light mode; in dark use uniform
      sc.grid.color = (k === "x" ? c.grid : (isDarkMode() ? c.grid : (sc.position === "left" ? "#e2e8f0" : "rgba(0,0,0,0.08)")));
    }
    if (sc.border) sc.border.color = c.grid;
  }
}

let chartZoomResetBtn: HTMLButtonElement | null = null;
let chartZoomHintEl: HTMLElement | null = null;
let chartDragStartX: number | null = null;
let chartDragCurrentX: number | null = null;
let chartIsDragging = false;
let zoomWindowBound = false;

function getZoomEls(): void {
  if (!chartZoomResetBtn) chartZoomResetBtn = document.getElementById("chart-zoom-reset") as HTMLButtonElement | null;
  if (!chartZoomHintEl) chartZoomHintEl = document.getElementById("chart-zoom-hint");
}

function setZoomUi(zoomed: boolean): void {
  getZoomEls();
  if (chartZoomResetBtn) chartZoomResetBtn.style.display = zoomed ? "" : "none";
  if (chartZoomHintEl) chartZoomHintEl.textContent = zoomed ? "Drag to zoom again · double-click to reset" : "Drag on chart to zoom";
}

export function resetChartZoom(): void {
  const chart = appState.rawDataChartInstance;
  if (!chart) return;
  const full = (chart as any).__fullExtent as { min: number; max: number } | undefined;
  if (!full) return;
  const x: any = (chart.options as any).scales?.x;
  if (x) { x.min = full.min; x.max = full.max; }
  (chart as any).__zoomed = false;
  (chart as any).__dragPx = null;
  setZoomUi(false);
  chart.update("none");
}

function installChartZoom(chart: Chart): void {
  const canvas = chart.canvas;
  getZoomEls();
  if (chartZoomResetBtn) {
    chartZoomResetBtn.onclick = () => resetChartZoom();
  }
  // bind per-canvas handlers once per canvas
  if (!(canvas as any).__zoomBound) {
    (canvas as any).__zoomBound = true;
    const getX = (ev: MouseEvent): number => {
      const r = canvas.getBoundingClientRect();
      return ev.clientX - r.left;
    };
    canvas.addEventListener("mousedown", (ev: MouseEvent) => {
      if (ev.button !== 0) return;
      if (appState.rawDataChartInstance?.canvas !== canvas) return;
      chartDragStartX = getX(ev);
      chartDragCurrentX = chartDragStartX;
      chartIsDragging = true;
    });
    canvas.addEventListener("dblclick", () => {
      if (appState.rawDataChartInstance?.canvas === canvas) resetChartZoom();
    });
  }

  // window handlers once globally (operate on current chart instance only)
  if (zoomWindowBound) return;
  zoomWindowBound = true;
  window.addEventListener("mousemove", (ev: MouseEvent) => {
    if (!chartIsDragging) return;
    const inst = appState.rawDataChartInstance as any;
    if (!inst) return;
    const r = inst.canvas.getBoundingClientRect();
    chartDragCurrentX = ev.clientX - r.left;
    inst.__dragPx = { a: chartDragStartX, b: chartDragCurrentX };
    inst.draw();
  });
  window.addEventListener("mouseup", (ev: MouseEvent) => {
    if (!chartIsDragging) return;
    chartIsDragging = false;
    const inst = appState.rawDataChartInstance as any;
    const start = chartDragStartX;
    chartDragStartX = null;
    chartDragCurrentX = null;
    if (!inst) return;
    inst.__dragPx = null;
    if (start == null) { inst.draw(); return; }
    const r = inst.canvas.getBoundingClientRect();
    const end = ev.clientX - r.left;
    const dx = Math.abs(end - start);
    if (dx < 8) { inst.draw(); return; }
    const xScale: any = inst.scales?.x;
    if (!xScale) return;
    const v1 = xScale.getValueForPixel(Math.min(start, end));
    const v2 = xScale.getValueForPixel(Math.max(start, end));
    if (v1 == null || v2 == null || !Number.isFinite(v1) || !Number.isFinite(v2) || v1 === v2) { inst.draw(); return; }
    const xOpt: any = inst.options.scales.x;
    xOpt.min = Math.min(v1, v2);
    xOpt.max = Math.max(v1, v2);
    inst.__zoomed = true;
    setZoomUi(true);
    inst.update("none");
  });
}

// Overlay plugin for drag selection
const zoomOverlayPlugin = {
  id: "zoomOverlay",
  afterDatasetsDraw(chart: any) {
    const sel = chart.__dragPx;
    if (!sel || sel.a == null || sel.b == null) return;
    const { ctx, chartArea } = chart;
    if (!chartArea) return;
    const left = Math.min(sel.a, sel.b);
    const right = Math.max(sel.a, sel.b);
    ctx.save();
    ctx.fillStyle = isDarkMode() ? "rgba(99,179,237,0.18)" : "rgba(49,130,206,0.15)";
    ctx.strokeStyle = isDarkMode() ? "#63b3ed" : "#3182ce";
    ctx.lineWidth = 1;
    ctx.fillRect(left, chartArea.top, right - left, chartArea.bottom - chartArea.top);
    ctx.strokeRect(left, chartArea.top, right - left, chartArea.bottom - chartArea.top);
    ctx.restore();
  }
};
// register once globally (safe if called multiple times)
let _zoomPluginRegistered = false;
function ensureZoomPlugin(): void {
  if (_zoomPluginRegistered) return;
  Chart.register(zoomOverlayPlugin as any);
  _zoomPluginRegistered = true;
}

// ------------------------------------------------------------------
// Summary cards — supports raw data (default) or binned histogram data
//
// v9.0 (#99, #100): raw-data cards carry a per-card Max/Latest toggle
// (design §17) — click switches that card, Shift+click switches all.
// Enabled only when the selected range is a single day equal to today.
// v9.2 (#101): the per-column modes are persisted to localStorage and
// restored at startup; v9.3 (#102): they are a standing per-column setting
// — no reset on date change (design §17.3); v9.4 (#103): headings show the
// bare column label — the mode prefix is the toggle pill's job, and
// histogram cards explain "Max average of …" via a title tooltip.
// ------------------------------------------------------------------

/** Per-column card mode (design §17.3) — standing setting, restored from
 *  localStorage and kept in sync with it on every change (v9.2, #101; v9.3, #102) */
const summaryCardModeByColumn = new Map<string, SummaryCardMode>(
  Object.entries(getSavedSummaryCardModes()),
);

/** The toggle is active only for a single-day selection of today (§17.2) */
function summaryCardsIsToday(): boolean {
  return appState.dateRangeFrom === appState.dateRangeTo && appState.dateRangeTo === todayStr();
}

export function updateSummaryCards(binnedMaxValues?: Map<string, { value: number; timestamp: string }> | null): void {
  summaryCardsPanel.innerHTML = "";

  if (appState.rawDataRows.length === 0 && !binnedMaxValues) {
    summaryCardsPanel.classList.remove("visible");
    return;
  }


  const isHistogramView = binnedMaxValues !== undefined && binnedMaxValues !== null;
  const dataRows = appState.rawDataRows;

  // No date-change reset (v9.3, #102): the modes are a standing per-column
  // setting — date navigation keeps them, non-today dates just display Max.
  const toggleEnabled = !isHistogramView && summaryCardsIsToday();

  const numericCols = getNumericColumnNames(
    appState.selectedColumnNames,
    dataRows,
    appState.columnMetadata,
    isHistogramView ? binnedMaxValues : null,
  );

  if (numericCols.length === 0) {
    summaryCardsPanel.classList.remove("visible");
    return;
  }

  summaryCardsPanel.classList.add("visible");

  for (let i = 0; i < numericCols.length; i++) {
    const col = numericCols[i];
    const meta = appState.columnMetadata.find((c: ColumnMeta) => c.name === col);
    const color = CHART_PALETTE[i % CHART_PALETTE.length];

    let value: number;
    let ts = "";

    if (isHistogramView && binnedMaxValues.has(meta?.label ?? col)) {
      const rec = binnedMaxValues.get(meta?.label ?? col)!;
      value = rec.value;
      ts = rec.timestamp;
    } else {
      // Single pass: max (first occurrence), min (first occurrence) and latest
      // (last sample, ties broken by the later row — design §17.2)
      let maxV = -Infinity;
      let maxTs = "";
      let minV = Infinity;
      let minTs = "";
      let curV: number | undefined;
      let curTs = "";
      let curT = -Infinity;
      for (const row of dataRows) {
        const v = row[col] as number;
        if (typeof v !== "number") continue;
        if (v > maxV) {
          maxV = v;
          maxTs = row.device_timestamp as string;
        }
        if (v < minV) {
          minV = v;
          minTs = row.device_timestamp as string;
        }
        const tMs = rowTimestampMs(row);
        if (tMs >= curT) {
          curV = v;
          curTs = row.device_timestamp as string;
          curT = tMs;
        }
      }
      const mode: SummaryCardMode = toggleEnabled ? (summaryCardModeByColumn.get(col) ?? "max") : (summaryCardModeByColumn.get(col) === "min" ? "min" : "max");
      if (mode === "latest") {
        value = curV!;
        ts = curTs;
      } else if (mode === "min") {
        value = minV;
        ts = minTs;
      } else {
        value = maxV;
        ts = maxTs;
      }
    }

    const rawMode: SummaryCardMode = summaryCardModeByColumn.get(col) ?? "max";
    // v9.7 (#113): Min is always available; Latest only when viewing today.
    // On non-today dates a stored/shifted "latest" displays as Max.
    const mode: SummaryCardMode = isHistogramView ? "max" : (rawMode === "latest" && !toggleEnabled ? "max" : rawMode);
    const label = meta ? meta.label : col;
    const unit = extractUnit(meta, col);
    const valueStr = unit ? `${fmtNum(value)} ${unit}` : fmtNum(value);
    const card = document.createElement("div");
    card.className = "summary-card";
    // v9.4 (#103): the heading is the bare column label — the raw-data mode
    // is carried by the toggle pill and the histogram "Max Average" wording
    // moved into a native tooltip, so headings always fit the card width
    if (isHistogramView) card.title = `Max average of ${label}`;

    if (!isHistogramView) {
      // Per-card mode toggle (design §17, v9.7 #113) — click cycles this card
      // (today: Max→Min→Latest→Max; non-today: Max→Min→Max). Shift+click
      // applies the chosen mode to every card.
      const cycle: SummaryCardMode[] = toggleEnabled ? ["max", "min", "latest"] : ["max", "min"];
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "card-toggle";
      toggle.textContent = mode === "latest" ? "Latest" : mode === "min" ? "Min" : "Max";
      toggle.dataset.mode = mode;
      toggle.title = toggleEnabled
        ? "Click to cycle this card (Max/Min/Latest). Shift+click to apply to all cards"
        : "Click to cycle this card (Max/Min). Shift+click to apply to all cards. Latest is available only when today is selected";
      toggle.addEventListener("click", (ev) => {
        const idx = cycle.indexOf(mode);
        const next: SummaryCardMode = cycle[(idx >= 0 ? idx + 1 : 0) % cycle.length];
        if (ev.shiftKey) {
          for (const c of numericCols) summaryCardModeByColumn.set(c, next);
        } else {
          summaryCardModeByColumn.set(col, next);
        }
        saveSummaryCardModes(Object.fromEntries(summaryCardModeByColumn)); // v9.2 (#101)
        updateSummaryCards();
      });
      card.appendChild(toggle);
    }

    card.insertAdjacentHTML(
      "beforeend",
      `<div class="label">${label}</div>
      <div class="value" style="color:${color}">${valueStr}</div>
      <div style="font-size:10px;color:#a0aec0;margin-top:2px">${ts}</div>`,
    );
    summaryCardsPanel.appendChild(card);
  }
}

// ------------------------------------------------------------------
// Resize handling for chart
// ------------------------------------------------------------------
function onChartResize(): void {
  if (appState.rawDataChartInstance) {
    appState.rawDataChartInstance.resize();
  }
}

const resizeObserver = new ResizeObserver(onChartResize);
resizeObserver.observe(rawDataChartCanvas.parentElement as HTMLElement);
globalThis.addEventListener("resize", onChartResize);

// ------------------------------------------------------------------
// Chart.js rendering — pure renderer.
// Caller owns the lifecycle (waiting-view, button control).
// ------------------------------------------------------------------
// ------------------------------------------------------------------
// Full-range x-axis extent (design §15.8, #85, #88)
// The x-axis always spans the whole selected range (single day: 00:00–24:00)
// at a fixed tick step — 5 min (1 day), 30 min (2–7 days), 60 min (>7 days).
// The step governs TICK PLACEMENT ONLY: the series plots every raw row at
// its actual timestamp — no bucketing, no smoothing (#88).
// ------------------------------------------------------------------
interface RowPoint {
  x: number; // epoch ms
  y: number;
  ts: string; // device_timestamp, for tooltips
}

function rowTimestampMs(row: Record<string, unknown>): number {
  const ts = row.device_timestamp;
  const t = typeof ts === "number" ? (ts > 1e12 ? ts : ts * 1000) : new Date(String(ts)).getTime();
  return t;
}

function buildFullRangeExtent(): {
  min: number;
  max: number;
  stepMs: number;
  tickFormat: (v: number) => string;
} {
  const start = new Date(`${appState.dateRangeFrom}T00:00:00`);
  // Inclusive calendar-day count (single day: from === to → 1 full day),
  // same convention as the updateRangeDays() fallback (v8.2 — #94)
  const days = Math.ceil((new Date(`${appState.dateRangeTo}T00:00:00`).getTime() - start.getTime()) / 86_400_000) + 1;

  const stepMinutes = days <= 1 ? 5 : days <= 7 ? 30 : 60;

  const fmtDay = (d: Date): string =>
    `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

  const tickFormat = (v: number): string => {
    const d = new Date(v);
    const hhmm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
    return isDateRange() ? `${fmtDay(d)} ${hhmm}` : hhmm;
  };

  return {
    min: start.getTime(),
    max: start.getTime() + days * 1440 * 60_000,
    stepMs: stepMinutes * 60_000,
    tickFormat,
  };
}

// ------------------------------------------------------------------
// Chart.js rendering — pure renderer.
// Caller owns the lifecycle (waiting-view, button control).
// ------------------------------------------------------------------
export function renderRawDataChart(): void {
  // Destroy existing chart
  if (appState.rawDataChartInstance) {
    appState.rawDataChartInstance.destroy();
    appState.rawDataChartInstance = null;
  }

  if (appState.rawDataRows.length === 0) {
    return;
  }

  // Full-range x-axis — axis always spans the whole selected range
  // (single day: 00:00–24:00); every raw row is plotted at its actual
  // timestamp — no bucketing, no smoothing (design §15.8, #85, #88)
  const extent = buildFullRangeExtent();

  const numericCols = getNumericColumnNames(appState.selectedColumnNames, appState.rawDataRows, appState.columnMetadata, null);

  // Step 1: Collect unique units in order of first appearance.
  // All units are collected first, then axes are split roughly equally
  // between left and right sides to support more than 4 unique units.
  const uniqueUnits: string[] = [];
  for (const col of numericCols) {
    const meta = appState.columnMetadata.find((c: ColumnMeta) => c.name === col);
    const unit = extractUnit(meta, col);
    if (unit && !uniqueUnits.includes(unit)) {
      uniqueUnits.push(unit);
    }
  }

  const mid = Math.ceil(uniqueUnits.length / 2);
  const unitAxisMap: Record<string, string> = {};
  const unitPosition: Record<string, string> = {};
  for (let i = 0; i < uniqueUnits.length; i++) {
    const unit = uniqueUnits[i];
    const position: "left" | "right" = i < mid ? "left" : "right";
    const idx = position === "left" ? i : i - mid;
    unitAxisMap[unit] = position === "left" ? `y-${idx}` : `yR-${idx}`;
    unitPosition[unit] = position;
  }

  // Step 2: Build scale configs — x is a linear time axis with the full
  // range extent and a fixed tick step; ticks govern placement only (#88)
  // deno-lint-ignore no-explicit-any
  const scales: Record<string, any> = {
    x: {
      display: true,
      type: "linear",
      min: extent.min,
      max: extent.max,
      ticks: {
        color: "#4a5568",
        stepSize: extent.stepMs,
        maxTicksLimit: isDateRange() ? 14 : 12,
        font: { size: 11 },
        maxRotation: 0,
        callback: (value: unknown) => extent.tickFormat(Number(value)),
      },
      grid: { display: false, drawBorder: true, color: "#e2e8f0" },
    },
  };
  for (const [unit, axisId] of Object.entries(unitAxisMap)) {
    const position = unitPosition[unit];
    const axisCfg: Record<string, unknown> = {
      position,
      title: {
        display: !!unit,
        text: unit,
        font: { size: 11, weight: "bold" },
      },
      ticks: { font: { size: 10 } },
      // Percentage units (SOC) always span 0–100 (design §15.8, #85)
      ...(unit === "%" ? { min: 0, max: 100 } : {}),
      grid: { color: position === "left" ? "#e2e8f0" : "rgba(0,0,0,0.08)" },
      border: {
        color: position === "left" ? "#94a3b8" : "rgba(0,0,0,0.08)",
      },
    };
    scales[axisId] = axisCfg;
  }

  // Step 3: Build datasets referencing the pre-created axes — one point per
  // raw data row at its actual timestamp; straight segments, no smoothing
  // (design §15.8, #88)
  const pointsByCol = new Map<string, RowPoint[]>();
  for (const col of numericCols) {
    const pts: RowPoint[] = [];
    for (const row of appState.rawDataRows) {
      const v = row[col];
      if (typeof v !== "number") continue;
      pts.push({ x: rowTimestampMs(row), y: v, ts: String(row.device_timestamp ?? "") });
    }
    pts.sort((a, b) => a.x - b.x);
    pointsByCol.set(col, pts);
  }

  const datasets = numericCols.map((col, i) => {
    const meta = appState.columnMetadata.find((c: ColumnMeta) => c.name === col);
    const unit = extractUnit(meta, col);
    const yAxisId = unitAxisMap[unit] ?? "y-0";

    return {
      label: unit ? `${meta ? meta.label : col} (${unit})` : meta ? meta.label : col,
      data: pointsByCol.get(col) ?? [],
      borderColor: CHART_PALETTE[i % CHART_PALETTE.length],
      backgroundColor: CHART_PALETTE[i % CHART_PALETTE.length] + "20",
      borderWidth: 1.5,
      showLine: true,
      pointRadius: 0,
      pointHoverRadius: 4,
      tension: 0, // straight segments — data peaks must be visible (#88)
      yAxisID: yAxisId,
    };
  });

  ensureZoomPlugin();
  appState.rawDataChartInstance = new Chart(rawDataChartCanvas, {
    type: "line",
    // No category labels: points carry their own x (epoch ms) on the
    // linear time axis; the full-range extent comes from scales.x (#88)
    data: { datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: { bottom: 10 } },
      interaction: {
        mode: "nearest",
        axis: "x",
        intersect: false,
      },
      plugins: {
        legend: {
          position: "bottom",
          labels: { boxWidth: 12, padding: 12, font: { size: 11 } },
        },
        tooltip: {
          callbacks: {
            title: (items) => {
              // Tooltip title: the hovered row's own device_timestamp (#88)
              const raw = items[0]?.raw as RowPoint | undefined;
              return raw && typeof raw.ts === "string" ? raw.ts : "";
            },
            label: (item) => ` ${item.dataset.label}: ${item.formattedValue}`,
          },
        },
      },
      scales,
    },
  });
  (appState.rawDataChartInstance as any).__fullExtent = { min: extent.min, max: extent.max };
  (appState.rawDataChartInstance as any).__zoomed = false;
  applyChartTheme(appState.rawDataChartInstance);
  installChartZoom(appState.rawDataChartInstance);
  setZoomUi(false);
  // ensure stale drag overlay cleared
  (appState.rawDataChartInstance as any).__dragPx = null;

  // Ensure chart renders at correct size after DOM paint
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      if (appState.rawDataChartInstance) appState.rawDataChartInstance.resize();
    });
  });

  (rawDataChartCanvas as unknown as { __chartInstance?: unknown }).__chartInstance = appState.rawDataChartInstance;
}
