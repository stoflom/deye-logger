// Copyright 2026 C Lombard
// SPDX-License-Identifier: Apache-2.0

// ============================================================
// NOTE: All changes MUST conform to frontend/frontend-design.md.
// Changes to the design document must be approved before implementation.
// ============================================================

// ============================================================
// Shared state, URL helpers, panel management
// DOM refs are imported from dom-refs.ts to avoid circular deps
// ============================================================

import { GridApi } from "ag-grid-community";
import { Chart } from "chart.js";
import * as domRefs from "./dom-refs";

// ------------------------------------------------------------------
// Types
// ------------------------------------------------------------------
export interface ColumnMeta {
  name: string;
  label: string;
  unit: string;
}

export type ViewMode = "chart" | "grid" | "histogram" | "histogram-grid" | "stats" | "stats-grid";

// ------------------------------------------------------------------
// Stats API types (GET /api/stats)
// ------------------------------------------------------------------
export interface StatsThreshold {
  cutoff: number;
  threshold: number;
  avgDailyMinutes: number;
  /** "range" (observed max/min range) | "cutoff" (percentage-unit columns) — design §16.2 */
  method: "range" | "cutoff";
}

export interface StatsEntry {
  column: string;
  label: string;
  unit: string;
  count: number;
  mean: number;
  stdDev: number;
  max: { value: number; timestamp: string };
  min: { value: number; timestamp: string };
  high: StatsThreshold;
  low: StatsThreshold;
}

// Data span (backend v4.5 §2.0, #97): first/last device_timestamp over the
// rows matching the query (including dayFilter); both null when no data.
export interface DataSpan {
  first: string | null;
  last: string | null;
}

export interface StatsResponse {
  stats: StatsEntry[];
  span?: DataSpan;
}

// ------------------------------------------------------------------
// Persistence helpers — localStorage
//
// v9.2 (#101): all localStorage JSON access goes through the generic
// loadJson/saveJson helpers so parse/corrupt-data and quota handling is
// implemented once instead of per feature.
// ------------------------------------------------------------------
const SELECTED_COLUMNS_KEY = "deye_selected_columns";
const CUSTOM_DEFAULT_KEY = "deye_custom_default_columns";
const SUMMARY_CARD_MODES_KEY = "deye_summary_card_modes"; // v9.2 (#101)
const THEME_KEY = "deye_theme"; // v9.7 (#111)

/** Read + JSON-parse a localStorage value, validated by `validate` (null → treat as absent). */
export function loadJson<T>(key: string, validate: (parsed: unknown) => T | null): T | null {
  const raw = localStorage.getItem(key);
  if (!raw) return null;
  try {
    return validate(JSON.parse(raw));
  } catch {
    // corrupt data — ignore
  }
  return null;
}

/** Write a value to localStorage as JSON (quota errors silently ignored). */
export function saveJson(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // quota exceeded — silently ignore
  }
}

export const DEFAULT_COLUMN_NAMES: string[] = [
  "current_power",
  "total_dc_power",
  "battery_power",
  "grid_power",
  "battery_soc",
];

function parseColumnList(parsed: unknown): Set<string> | null {
  if (Array.isArray(parsed) && parsed.length > 0 && parsed.every((c) => typeof c === "string")) {
    const set = new Set(parsed);
    set.add("device_timestamp");
    return set;
  }
  return null;
}

export function getDefaultColumnNames(): Set<string> {
  // Returns the effective default column set.
  // Priority: custom default → hardcoded default.
  // Used by the "Default" button and as fallback when no selection is saved.
  const custom = loadJson<Set<string>>(CUSTOM_DEFAULT_KEY, parseColumnList);
  if (custom) return custom;
  const def = new Set(DEFAULT_COLUMN_NAMES);
  def.add("device_timestamp");
  return def;
}

/**
 * Get the columns that should be displayed.
 * Priority: saved selection → default columns (custom → hardcoded).
 * Called once at startup to initialise appState.selectedColumnNames.
 */
export function getInitialSelectedColumns(): Set<string> {
  const saved = loadJson<Set<string>>(SELECTED_COLUMNS_KEY, parseColumnList);
  if (saved) return saved;
  return getDefaultColumnNames();
}

export function saveSelectedColumnNames(columnNames: Set<string>): void {
  saveJson(SELECTED_COLUMNS_KEY, [...columnNames]);
}

export function saveCustomDefaultColumns(columnNames: Set<string>): void {
  saveJson(CUSTOM_DEFAULT_KEY, [...columnNames]);
}

export function resetCustomDefaultColumns(): void {
  localStorage.removeItem(CUSTOM_DEFAULT_KEY);
}

// ------------------------------------------------------------------
// Summary-card Max/Latest toggle modes — persistence (v9.2, #101, §17.3)
// ------------------------------------------------------------------
export type SummaryCardMode = "max" | "min" | "latest";
/** Per-column card mode: column name → "max" | "min" | "latest" (design §17.3, v9.7 #112) */
export type SummaryCardModes = Record<string, SummaryCardMode>;

function parseSummaryCardModes(parsed: unknown): SummaryCardModes | null {
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return null;
  const out: SummaryCardModes = {};
  for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
    // v9.7 (#112): accept legacy "max"/"latest" and new "min"; unknown values ignored (fall back to Max)
    if (v === "max" || v === "min" || v === "latest") out[k] = v;
  }
  return out; // empty object = all defaults, still valid
}

/** Saved per-column card modes; `{}` when nothing valid is stored (all Max). */
export function getSavedSummaryCardModes(): SummaryCardModes {
  return loadJson<SummaryCardModes>(SUMMARY_CARD_MODES_KEY, parseSummaryCardModes) ?? {};
}

export function saveSummaryCardModes(modes: SummaryCardModes): void {
  saveJson(SUMMARY_CARD_MODES_KEY, modes);
}

// ------------------------------------------------------------------
// Theme preference (v9.7 — #111). Persisted as "dark" | "light".
// ------------------------------------------------------------------
export type ThemeMode = "dark" | "light";

export function getSavedTheme(): ThemeMode {
  const raw = localStorage.getItem(THEME_KEY);
  return raw === "dark" ? "dark" : "light";
}

export function saveTheme(theme: ThemeMode): void {
  try { localStorage.setItem(THEME_KEY, theme); } catch { /* quota */ }
}

// ------------------------------------------------------------------
// Global application state
// ------------------------------------------------------------------
// Shared 16-color chart palette (design §16.1). Used by chart.ts for
// line-chart datasets and by stats-view.ts for stat-card accents; cycle
// as CHART_PALETTE[i % CHART_PALETTE.length] so a measurement always
// keeps the same color across views.
export const CHART_PALETTE: string[] = [
  "#3182ce", "#e53e3e", "#38a169", "#d69e2e", "#805ad5",
  "#dd6b20", "#319795", "#d53f8c", "#2b6cb0", "#c53030",
  "#276749", "#b7791f", "#6b46c1", "#c05621", "#285e61",
  "#97266d",
];

export const appState = {
  columnMetadata: [] as ColumnMeta[],
  selectedColumnNames: getInitialSelectedColumns(),
  dateRangeFrom: "",
  dateRangeTo: "",
  minAvailableDate: "",
  maxAvailableDate: "",
  rawDataRows: [] as Array<Record<string, unknown>>,
  binnedDataRows: [] as Array<Record<string, unknown>>,
  statsResult: null as StatsResponse | null,
  rangeSpan: null as DataSpan | null, // v8.4 (#97) — span field of the last data-endpoint response
  rawDataGridApi: null as GridApi | null,
  rawDataChartInstance: null as Chart | null,
  activeView: "chart" as ViewMode,
  refreshing: false, // v8.0 (#89) — background database refresh in flight
};

// ------------------------------------------------------------------
// DOM refs — re-exported from dom-refs.ts
// ------------------------------------------------------------------
export const {
  dateFromInput,
  dateToInput,
  prevDayBtn,
  nextDayBtn,
  todayBtn,
  refreshBtn,
  columnsToggleBtn,
  viewToggleBtn,
  chartBtn,
  histogramToggleBtn,
  exportCsvBtn,
  themeToggleBtn,
  binSizeSelect,
  dayFilterSelect,
  waitingViewPanel,
  waitingViewTextEl,
  errorViewPanel,
  errorViewMessageEl,
  errorViewCloseBtn,
  infoViewPanel,
  infoViewMessageEl,
  columnsViewPanel,
  columnsViewInner,
  histogramControls,
  summaryCardsPanel,
  rawDataChartView,
  rawDataGridView,
  histogramView,
  histogramGridView,
  histogramScroll,
  statsViewPanel,
  statsBtn,
  highCutoffSelect,
  lowCutoffSelect,
  dayFilterGroup,
  statsCutoffs,
  rangeDaysEl,
  refreshStatusEl,
  rawDataGridContainer,
  histogramGridContainer,
  rawDataChartCanvas,
  rowCountEl,
  versionBadgeEl,
  viewLabelEl,
} = domRefs;

// ------------------------------------------------------------------
// Waiting view API
// ------------------------------------------------------------------
export const waitingView = {
  show(): void {
    waitingViewPanel.classList.add("visible");
  },
  hide(): void {
    waitingViewPanel.classList.remove("visible");
  },
  setText(text: string): void {
    waitingViewTextEl.textContent = text;
  },
};

// ------------------------------------------------------------------
// Error view API
// ------------------------------------------------------------------
export const errorView = {
  show(message: string): void {
    errorViewMessageEl.textContent = message;
    errorViewPanel.classList.add("visible");
  },
  hide(): void {
    errorViewPanel.classList.remove("visible");
  },
};

// ------------------------------------------------------------------
// Info view API — non-modal, no close button
// ------------------------------------------------------------------
export const infoView = {
  show(message: string): void {
    infoViewMessageEl.innerHTML = message;
    infoViewPanel.classList.add("visible");
  },
  hide(): void {
    infoViewPanel.classList.remove("visible");
  },
};

// ------------------------------------------------------------------
// Panel visibility — mutual exclusion
// Exactly one content panel is visible at a time.
// Called by setView at step 2 and step 4.
// ------------------------------------------------------------------
const ALL_PANELS = [
  waitingViewPanel,
  errorViewPanel,
  infoViewPanel,
  columnsViewPanel,
  rawDataChartView,
  rawDataGridView,
  histogramView,
  histogramGridView,
  statsViewPanel,
];

const PANEL_ID_MAP: Record<string, HTMLElement> = {
  waiting: waitingViewPanel,
  error: errorViewPanel,
  info: infoViewPanel,
  columns: columnsViewPanel,
  "raw-data-chart": rawDataChartView,
  "raw-data-grid": rawDataGridView,
  histogram: histogramView,
  "histogram-grid": histogramGridView,
  stats: statsViewPanel,
};

/** Hide all content panels and show only the specified one */
export function showPanel(panelId: string): void {
  ALL_PANELS.forEach((panel) => panel.classList.remove("visible"));
  const target = PANEL_ID_MAP[panelId];
  if (target) target.classList.add("visible");
}

/** Hide all data view panels (keep waiting/error visible if needed) */
export function hideAllDataPanels(): void {
  [
    infoViewPanel,
    columnsViewPanel,
    rawDataChartView,
    rawDataGridView,
    histogramView,
    histogramGridView,
    statsViewPanel,
  ].forEach((panel) => panel.classList.remove("visible"));
}

// ------------------------------------------------------------------
// Button disable/enable — managed exclusively by setView
// ------------------------------------------------------------------
const ALL_CONTROLS: (HTMLElement | null)[] = [
  dateFromInput,
  dateToInput,
  prevDayBtn,
  nextDayBtn,
  todayBtn,
  refreshBtn,
  columnsToggleBtn,
  viewToggleBtn,
  chartBtn,
  histogramToggleBtn,
  exportCsvBtn,
  binSizeSelect,
  dayFilterSelect,
  statsBtn,
  highCutoffSelect,
  lowCutoffSelect,
];

function setElementDisabled(el: HTMLElement | null, disabled: boolean): void {
  if (!el) return;
  try {
    (el as HTMLButtonElement | HTMLInputElement | HTMLSelectElement).disabled = disabled;
  } catch {
    // ignore
  }
}

export function disableAllControls(): void {
  ALL_CONTROLS.forEach((el) => setElementDisabled(el, true));
}

export function enableAllControls(): void {
  ALL_CONTROLS.forEach((el) => setElementDisabled(el, false));
}

const CONTROL_KEYS: Record<string, HTMLElement | null> = {
  dateFrom: dateFromInput,
  dateTo: dateToInput,
  prevDay: prevDayBtn,
  nextDay: nextDayBtn,
  today: todayBtn,
  refresh: refreshBtn,
  columnsToggle: columnsToggleBtn,
  viewToggle: viewToggleBtn,
  chart: chartBtn,
  histogramToggle: histogramToggleBtn,
  exportCsv: exportCsvBtn,
  binSize: binSizeSelect,
  dayFilter: dayFilterSelect,
  stats: statsBtn,
  highCutoff: highCutoffSelect,
  lowCutoff: lowCutoffSelect,
};

/**
 * Disable all controls, then enable only the ones listed by key.
 * Used for columns-view where only `Back` (columnsToggle) is enabled.
 */
export function enableOnlyControls(enableKeys: string[]): void {
  disableAllControls();
  for (const key of enableKeys) {
    const el = CONTROL_KEYS[key];
    if (el) setElementDisabled(el, false);
  }
}

// ------------------------------------------------------------------
// Summary cards visibility
// ------------------------------------------------------------------
export function showSummaryCards(): void {
  summaryCardsPanel.classList.add("visible");
}

export function hideSummaryCards(): void {
  summaryCardsPanel.classList.remove("visible");
}

// ------------------------------------------------------------------
// Histogram controls visibility — toggle inside title bar
// ------------------------------------------------------------------
export function showHistogramPanel(): void {
  histogramControls.style.display = "";
}

export function hideHistogramPanel(): void {
  histogramControls.style.display = "none";
}

export function showDayFilterGroup(): void {
  dayFilterGroup.style.display = "";
}

export function hideDayFilterGroup(): void {
  dayFilterGroup.style.display = "none";
}

export function showStatsCutoffs(): void {
  statsCutoffs.style.display = "";
}

export function hideStatsCutoffs(): void {
  statsCutoffs.style.display = "none";
}

// ------------------------------------------------------------------
// Utility helpers
// ------------------------------------------------------------------
export function fmtNum(v: unknown): string {
  if (v === null || v === undefined || typeof v !== "number") return "\u2014";
  return v.toLocaleString(undefined, { maximumFractionDigits: 1 });
}

export function isDateRange(): boolean {
  return appState.dateRangeFrom !== appState.dateRangeTo;
}

/**
 * Format a duration in ms as a days/hours interval for the status bar (v8.2, #94).
 * < 24 h → "6.5 hours" (exactly 1 h → "1 hour").
 * >= 24 h → "3 days 4.5 hours"; a fractional remainder rounding to 0 (or 24.0 h)
 * collapses to / carries into whole days: "3 days".
 */
export function formatIntervalMs(ms: number): string {
  const totalTenths = Math.round(ms / 360_000); // hours, 0.1 h resolution
  const days = Math.floor(totalTenths / 240);
  const remTenths = totalTenths - days * 240;
  const remHours = remTenths / 10;
  if (days === 0) {
    return remTenths === 10 ? "1 hour" : `${remHours} hours`;
  }
  const dayStr = days === 1 ? "1 day" : `${days} days`;
  return remTenths === 0 ? dayStr : `${dayStr} ${remHours} hours`;
}

/**
 * Update the status-bar interval for the selected date range (v8.2, #94;
 * backend-provided span v8.4, #97).
 * Shows the span of available data — the `span` field (first → last
 * device_timestamp over the rows feeding the current view, including the
 * day filter) stored in appState.rangeSpan by every renderer — as e.g.
 * "6.5 hours" or "3 days 4.5 hours"; falls back to the inclusive
 * calendar-day count when no data matches the query.
 * Called on every successful render (setView STEP 5).
 */
export function updateRangeDays(): void {
  const span = appState.rangeSpan;
  if (span?.first && span?.last) {
    const first = Date.parse(span.first);
    const last = Date.parse(span.last);
    if (!Number.isNaN(first) && !Number.isNaN(last) && last >= first) {
      rangeDaysEl.textContent = formatIntervalMs(last - first);
      return;
    }
  }
  const from = new Date(`${appState.dateRangeFrom}T00:00:00`);
  const to = new Date(`${appState.dateRangeTo}T00:00:00`);
  const days = Math.ceil((to.getTime() - from.getTime()) / 86_400_000) + 1;
  rangeDaysEl.textContent = days === 1 ? "1 day" : `${days} days`;
}

export function todayStr(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function updateNavButtonStates(): void {
  prevDayBtn.disabled = !appState.minAvailableDate || appState.dateRangeFrom <= appState.minAvailableDate;
  // allow navigating to today even if maxAvailableDate is in the past (no data yet)
  const effectiveMax = appState.maxAvailableDate > todayStr() ? appState.maxAvailableDate : todayStr();
  nextDayBtn.disabled = !appState.maxAvailableDate || appState.dateRangeTo >= effectiveMax;
}

export function extractUnit(meta: ColumnMeta | undefined, fallback?: string): string {
  if (meta && meta.unit) return meta.unit;
  // Fallback: parse from label (legacy support)
  const label = meta?.label ?? fallback ?? "";
  const match = label.match(/\((.+)\)$/);
  return match ? match[1] : "";
}

export function getNumericColumnNames(
  selectedNames: Set<string>,
  dataRows: Array<Record<string, unknown>>,
  metadata: ColumnMeta[],
  binnedMaxValues?: Map<string, { value: number; timestamp: string }> | null,
): string[] {
  const cols = [...selectedNames];
  return cols.filter((col) => {
    if (col === "device_timestamp" || col === "inverter_sn" || col === "fetch_timestamp") return false;
    if (binnedMaxValues) {
      const meta = metadata.find((c) => c.name === col);
      return binnedMaxValues.has(meta?.label ?? col);
    }
    // A column is numeric when it has at least one numeric sample — 0 is a
    // valid value, not a "no data" marker (design v8.1, #90): all-zero
    // columns must still be carded and plotted.
    return dataRows.some((row) => typeof row[col] === "number");
  });
}

// ------------------------------------------------------------------
// URL state — parse and serialize view parameters
// ------------------------------------------------------------------
export interface ParsedUrlState {
  view: ViewMode;
  dateFrom: string;
  dateTo: string;
  binSize: string;
  dayFilter: string;
  highCutoff: string;
  lowCutoff: string;
}

export function getUrlState(): ParsedUrlState {
  const params = new URLSearchParams(window.location.search);

  const validViews: ViewMode[] = ["chart", "grid", "histogram", "histogram-grid", "stats", "stats-grid"];
  const validHighCutoffs = ["50", "75", "90", "95", "99"];
  const validLowCutoffs = ["1", "5", "10", "25", "50"];
  const rawView = params.get("view");
  const view = (rawView as ViewMode) ?? "chart";
  if (!validViews.includes(view)) {
    const today = todayStr();
    return { view: "chart", dateFrom: appState.dateRangeFrom || today, dateTo: appState.dateRangeTo || today, binSize: "15", dayFilter: "all", highCutoff: "95", lowCutoff: "5" };
  }

  const dateFrom = params.get("from") || params.get("date") || appState.dateRangeFrom || todayStr();
  const dateTo = params.get("to") || params.get("date") || appState.dateRangeTo || todayStr();
  const binSize = params.get("binSize") || "15";
  const dayFilter = params.get("dayFilter") || "all";
  const rawHigh = params.get("highCutoff") ?? "";
  const rawLow = params.get("lowCutoff") ?? "";
  const highCutoff = validHighCutoffs.includes(rawHigh) ? rawHigh : "95";
  const lowCutoff = validLowCutoffs.includes(rawLow) ? rawLow : "5";

  return { view, dateFrom, dateTo, binSize, dayFilter, highCutoff, lowCutoff };
}

export function buildUrlString(
  view: string,
  from: string,
  to: string,
  opts?: { binSize?: string; dayFilter?: string; highCutoff?: string; lowCutoff?: string },
): string {
  const params = new URLSearchParams();
  params.set("view", view);

  if (from !== to) {
    params.set("from", from);
    params.set("to", to);
  } else {
    params.set("date", from);
  }

  const binSize = opts?.binSize;
  if (binSize && binSize !== "15") {
    params.set("binSize", binSize);
  }

  const dayFilter = opts?.dayFilter;
  if (dayFilter && dayFilter !== "all") {
    params.set("dayFilter", dayFilter);
  }

  // Defaults (95/5) are omitted from the URL
  const highCutoff = opts?.highCutoff;
  if (highCutoff && highCutoff !== "95") {
    params.set("highCutoff", highCutoff);
  }

  const lowCutoff = opts?.lowCutoff;
  if (lowCutoff && lowCutoff !== "5") {
    params.set("lowCutoff", lowCutoff);
  }

  const query = params.toString();
  return query ? `?${query}` : window.location.pathname;
}

// ------------------------------------------------------------------
// Fetch helper with timeout
// ------------------------------------------------------------------
export async function fetchWithTimeout(url: string, timeoutMs: number, init?: RequestInit): Promise<Response> {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const signal = controller.signal;
    const res = await fetch(url, { ...init, signal });
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      throw new Error(errBody.error || `Server error ${res.status}`);
    }
    return res;
  } catch (err) {
    if (err && typeof err === "object" && "name" in err && err.name === "AbortError") {
      throw new Error(`Request timed out after ${timeoutMs / 1000}s`);
    }
    throw err;
  } finally {
    clearTimeout(timeoutId);
  }
}

// ------------------------------------------------------------------
// Renderer result type
// ------------------------------------------------------------------
export interface RenderOk {
  ok: true;
}
