// Copyright 2026 C Lombard
// SPDX-License-Identifier: Apache-2.0

// ============================================================
// NOTE: All changes MUST conform to frontend/frontend-design.md.
// Changes to the design document must be approved before implementation.
// ============================================================

/// <reference lib="dom" />

// major.minor must agree with the design doc version (frontend-design.md **Status**)
export const FRONTEND_VERSION = "9.7.0";

import { ModuleRegistry } from "ag-grid-community";
import { CsvExportModule, ColumnAutoSizeModule, TextFilterModule, NumberFilterModule, DateFilterModule } from "ag-grid-community";
import { Chart, registerables } from "chart.js";

ModuleRegistry.registerModules([CsvExportModule, ColumnAutoSizeModule, TextFilterModule, NumberFilterModule, DateFilterModule]);
Chart.register(...registerables);

import {
  appState,
  type DataSpan,
  dateFromInput,
  dateToInput,
  refreshBtn,
  columnsToggleBtn,
  viewToggleBtn,
  chartBtn,
  histogramToggleBtn,
  statsBtn,
  binSizeSelect,
  dayFilterSelect,
  highCutoffSelect,
  lowCutoffSelect,
  showDayFilterGroup,
  hideDayFilterGroup,
  showStatsCutoffs,
  hideStatsCutoffs,
  updateRangeDays,
  exportCsvBtn,
  themeToggleBtn,
  versionBadgeEl,
  viewLabelEl,
  rowCountEl,
  refreshStatusEl,
  waitingView,
  errorView,
  errorViewCloseBtn,
  errorViewPanel,
  infoView,
  columnsViewPanel,
  showPanel,
  hideAllDataPanels,
  showSummaryCards,
  hideSummaryCards,
  showHistogramPanel,
  hideHistogramPanel,
  disableAllControls,
  enableAllControls,
  enableOnlyControls,
  isDateRange,
  todayStr,
  updateNavButtonStates,
  buildUrlString,
  getUrlState,
  fetchWithTimeout,
  saveSelectedColumnNames,
  getSavedTheme,
  saveTheme,
  type ThemeMode,
  ViewMode,
  RenderOk,
} from "./shared";

import { renderRawDataChart, updateSummaryCards, applyChartTheme } from "./chart";
import { initRawDataGrid, updateRawDataGrid, initHistogramGrid, updateHistogramGrid, getHistogramGridApi, buildHistogramGridCols } from "./data-grid";
import { renderHistogramCharts, histogramMaxAverageValues, fetchHistogramData, histogramResultToRows, getHistogramChartInstances } from "./histogram-chart";
import { renderStatsView } from "./stats-view";
import { renderColumnCheckboxes } from "./columns";
import { wireDateNavigation } from "./navigation";
import { wireAboutDialog } from "./about"; // v9.5 — #110 (design §18)

// ------------------------------------------------------------------
// setView options
// ------------------------------------------------------------------
interface SetViewOptions {
  replace?: boolean;   // use replaceState instead of pushState (default: false)
  columns?: boolean;   // show columns selection panel (pushes history entry with columns marker)
}
// NOTE (v8.0 — #89): the `refresh` option is removed — refresh is a background
// operation (runBackgroundRefresh(), design §10.3) that no longer routes through setView.

// ------------------------------------------------------------------
// Pure data fetcher — no rendering, no control management.
// Returns raw data rows; caller is responsible for lifecycle.
// ------------------------------------------------------------------
async function fetchRawDataRows(
  updateWaiting: (text: string) => void,
): Promise<{ rows: Record<string, unknown>[]; span: DataSpan | null }> {
  updateWaiting("Fetching raw data…");

  const cols = [...appState.selectedColumnNames];
  if (!cols.includes("device_timestamp")) {
    cols.unshift("device_timestamp");
  }
  if (cols.length === 0) {
    throw new Error("Select at least one column to display.");
  }

  const range = isDateRange();
  const from = appState.dateRangeFrom;
  const to = appState.dateRangeTo;

  if (range && (!from || !to)) {
    throw new Error("Select start and end dates.");
  }

  let url: string;
  if (range) {
    url = `/api/data-range?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}&columns=${encodeURIComponent(cols.join(","))}`;
  } else {
    url = `/api/data?date=${encodeURIComponent(to)}&columns=${encodeURIComponent(cols.join(","))}`;
  }

  const res = await fetchWithTimeout(url, 30_000);
  const parsed = (await res.json()) as { rows: Record<string, unknown>[]; span?: DataSpan };
  return { rows: parsed.rows, span: parsed.span ?? null }; // span — v8.4 (#97)
}

// ------------------------------------------------------------------
// Renderers — pure render, return RenderOk or throw
// Each renderer calls updateWaiting() before async operations.
// ------------------------------------------------------------------
async function renderRawDataChartView(updateWaiting: (text: string) => void): Promise<RenderOk> {
  const { rows, span } = await fetchRawDataRows(updateWaiting);
  appState.rawDataRows = rows;
  appState.rangeSpan = span; // v8.4 (#97) — status-bar interval (§10.0)
  rowCountEl.textContent = `${rows.length.toLocaleString()} rows`;

  updateSummaryCards(null);
  updateWaiting("Drawing chart…");
  renderRawDataChart();
  return { ok: true };
}

async function renderRawDataGridView(updateWaiting: (text: string) => void): Promise<RenderOk> {
  const { rows, span } = await fetchRawDataRows(updateWaiting);
  appState.rawDataRows = rows;
  appState.rangeSpan = span; // v8.4 (#97) — status-bar interval (§10.0)
  rowCountEl.textContent = `${rows.length.toLocaleString()} rows`;

  updateSummaryCards(null);
  updateWaiting("Building grid…");
  if (!appState.rawDataGridApi) initRawDataGrid(); else updateRawDataGrid();
  return { ok: true };
}

async function renderHistogramView(updateWaiting: (text: string) => void): Promise<RenderOk> {
  await renderHistogramCharts(updateWaiting);
  updateSummaryCards(histogramMaxAverageValues ?? null);
  rowCountEl.textContent = `${histogramMaxAverageValues?.size ?? 0} metrics`;
  return { ok: true };
}

async function renderHistogramGridView(updateWaiting: (text: string) => void): Promise<RenderOk> {
  updateWaiting("Fetching histogram data…");
  const result = await fetchHistogramData();
  updateWaiting("Building grid…");

  const rows = histogramResultToRows(result);
  rowCountEl.textContent = `${rows.length.toLocaleString()} bins`;

  updateSummaryCards(histogramMaxAverageValues ?? null);

  const colDefs = buildHistogramGridCols(result.datasets);
  const histogramGridApi = getHistogramGridApi();
  if (!histogramGridApi) {
    initHistogramGrid(colDefs, rows);
  } else {
    updateHistogramGrid(colDefs, rows);
  }
  return { ok: true };
}

async function renderColumnsView(updateWaiting: (text: string) => void): Promise<RenderOk> {
  updateWaiting("Loading column definitions…");
  // Fetch metadata if not yet loaded
  if (appState.columnMetadata.length === 0) {
    const res = await fetchWithTimeout("/api/columns", 10_000);
    appState.columnMetadata = await res.json();
  }
  updateWaiting("Rendering column panel…");
  renderColumnCheckboxes();
  return { ok: true };
}

// ------------------------------------------------------------------
// Button label updater — called by setView at step 5
// ------------------------------------------------------------------
function updateButtonLabels(view: ViewMode): void {
  const isAnyGrid = view === "grid" || view === "histogram-grid" || view === "stats-grid";
  const isHistogramMode = view === "histogram" || view === "histogram-grid";
  const isStats = view === "stats" || view === "stats-grid";

  // Export button — visible only in grid views
  exportCsvBtn.style.display = isAnyGrid ? "" : "none";

  // Major view buttons (Series / Histogram / Stats) — hidden in grid views
  // (and in the columns view, handled by setView); the active view's button
  // is disabled (grey), the other two stay blue (#62). Hidden (grid views)
  // buttons are disabled too, since enableAllControls() after rendering
  // would otherwise leave them enabled (though invisible) (#77).
  const showMajor = !isAnyGrid;
  chartBtn.style.display = showMajor ? "" : "none";
  histogramToggleBtn.style.display = showMajor ? "" : "none";
  statsBtn.style.display = showMajor ? "" : "none";
  chartBtn.disabled = !showMajor || view === "chart";
  histogramToggleBtn.disabled = !showMajor || view === "histogram";
  statsBtn.disabled = !showMajor || view === "stats";
  chartBtn.classList.remove("active");
  histogramToggleBtn.classList.remove("active");
  statsBtn.classList.remove("active");

  // Grid utility button — opens the grid for the currently-selected view;
  // in grid views it reads `Back` and returns to the view that opened it (#62)
  if (isAnyGrid) {
    viewToggleBtn.textContent = "Back";
    // Blue (active) while in a grid view, matching #columns-toggle in the
    // Select view, to emphasize the way back (#76)
    viewToggleBtn.classList.add("active");
    viewToggleBtn.title =
      view === "grid"
        ? "Return to the Series view"
        : view === "histogram-grid"
          ? "Return to the Histogram view"
          : "Return to the Stats view";
  } else {
    viewToggleBtn.textContent = "\uD83D\uDCCB Grid";
    viewToggleBtn.title =
      view === "chart"
        ? "Show the chart data as a grid"
        : view === "histogram"
          ? "Show the histogram data as a grid"
          : "Show the statistics as a grid (table)";
    viewToggleBtn.classList.remove("active");
  }

  // Title-bar control groups
  if (isHistogramMode) {
    showHistogramPanel();
  } else {
    hideHistogramPanel();
  }
  if (isHistogramMode || isStats) {
    showDayFilterGroup();
  } else {
    hideDayFilterGroup();
  }
  if (isStats) {
    showStatsCutoffs();
  } else {
    hideStatsCutoffs();
  }

  // Update bin size from state
  // (handled by caller setting binSizeSelect.value)
}

// ------------------------------------------------------------------
// setView — single entry point with unified lifecycle
// ------------------------------------------------------------------
async function setView(
  view: ViewMode,
  opts: SetViewOptions = {},
): Promise<void> {
  const { replace = false, columns: showColumns = false } = opts;

  // STEP 1: Disable all buttons (debounce protection)
  disableAllControls();

  // STEP 2: Show waiting-view, hide all other panels
  hideAllDataPanels();
  hideSummaryCards();
  waitingView.show();
  waitingView.setText("Loading…");

  // Update state
  appState.activeView = view;

  try {
    // STEP 3: Determine render path from flags + state
    if (showColumns) {
      // --- Columns view (stateful — pushes history entry so browser back
      //     returns to the previous data view instead of leaving the app) ---
      await renderColumnsView((text) => waitingView.setText(text));

      // STEP 4a: Columns success
      waitingView.hide();
      showPanel("columns");
      columnsToggleBtn.textContent = "Back";
      columnsToggleBtn.title = "Close the panel and return to the view that opened it";
      columnsToggleBtn.classList.add("active");
      // Only the columns toggle (`Back`) is enabled in the columns view and the
      // major-view buttons are hidden — the panel returns only via `Back` (#62)
      chartBtn.style.display = "none";
      histogramToggleBtn.style.display = "none";
      statsBtn.style.display = "none";
      enableOnlyControls(["columnsToggle"]);

      // Push columns entry — URL unchanged (panel is not bookmarkable),
      // payload carries the columns marker for fast popstate restoration.
      const columnsUrl = window.location.pathname + window.location.search;
      const columnsHistoryMethod = replace ? history.replaceState : history.pushState;
      columnsHistoryMethod.call(history, { view, columns: true }, "", columnsUrl);
      return;
    }

    // Reset columns toggle button — it may still show "Back" (active)
    // if the columns panel was closed via browser back (popstate restores the
    // data view directly, bypassing the columnsToggleBtn click handler). #48
    columnsToggleBtn.textContent = "\u2630 Select";
    columnsToggleBtn.title = "Select columns to display";
    columnsToggleBtn.classList.remove("active");

    // --- Normal data render ---
    const isHistogramMode = view === "histogram" || view === "histogram-grid";
    const isStats = view === "stats" || view === "stats-grid";

    // Sync date inputs with state
    dateFromInput.value = appState.dateRangeFrom;
    dateToInput.value = appState.dateRangeTo;

    // Sync bin size select
    if (isHistogramMode) {
      // bin size is already synced from URL state by caller
    }

    // Dispatch to appropriate renderer
    if (view === "chart") {
      await renderRawDataChartView((text) => waitingView.setText(text));
    } else if (view === "grid") {
      await renderRawDataGridView((text) => waitingView.setText(text));
    } else if (view === "histogram-grid") {
      await renderHistogramGridView((text) => waitingView.setText(text));
    } else if (view === "histogram") {
      await renderHistogramView((text) => waitingView.setText(text));
    } else if (isStats) {
      await renderStatsView((text) => waitingView.setText(text), view === "stats-grid");
    }

    // Check for empty data — show info-view instead of data view
    const isEmptyRawData = (view === "chart" || view === "grid") && appState.rawDataRows.length === 0;
    const isEmptyHistogram = isHistogramMode && (histogramMaxAverageValues?.size ?? 0) === 0;
    const isEmptyStats = isStats && (appState.statsResult?.stats.length ?? 0) === 0;

    if (isEmptyRawData || isEmptyHistogram || isEmptyStats) {
      // Build contextual no-data message
      const range = isDateRange();
      const from = appState.dateRangeFrom;
      const to = appState.dateRangeTo;

      let message: string;
      if (isEmptyStats) {
        message = "No statistics available for the selected date range. Click <strong>Refresh</strong> to sync from the inverter, or select a different date range.";
      } else if (isEmptyHistogram) {
        message = "No histogram data available for the selected date range. Click <strong>Refresh</strong> to sync from the inverter, or select a different date.";
      } else if (range) {
        message = `No data found for <strong>${from}</strong> to <strong>${to}</strong>. Click <strong>Refresh</strong> to sync from the inverter, or select a different date range.`;
      } else {
        message = `No data found for <strong>${to}</strong>. Click <strong>Refresh</strong> to sync from the inverter, or select a different date.`;
      }

      // STEP 4b: Empty data — show info-view (transient, no history push)
      waitingView.hide();
      infoView.show(message);
      showPanel("info");
      updateRangeDays(); // no rows → calendar-day fallback (v8.2 — #94)
      enableAllControls();
      syncRefreshButton(); // v8.0 (#89) — keep refresh disabled while a background refresh is in flight
      updateNavButtonStates();
      return;
    }

    // STEP 4c: Normal data success
    waitingView.hide();

    // Show appropriate panel
    if (view === "chart") {
      showPanel("raw-data-chart");
    } else if (view === "grid") {
      showPanel("raw-data-grid");
    } else if (view === "histogram-grid") {
      showPanel("histogram-grid");
    } else if (view === "histogram") {
      showPanel("histogram");
    } else if (isStats) {
      showPanel("stats");
    }

    // Summary cards bar is hidden in stats view — the stat cards ARE the content
    if (!isStats) showSummaryCards();

    // Update view label in status bar
    const viewLabels: Record<ViewMode, string> = {
      chart: "Series",
      grid: "Data Grid",
      histogram: "Histogram",
      "histogram-grid": "Histogram Grid",
      stats: "Stats",
      "stats-grid": "Stats Grid",
    };
    viewLabelEl.textContent = viewLabels[view] ?? view;

    // Status-bar interval for the selected range (data span, v8.2)
    updateRangeDays();

    // Push URL history
    const url = buildUrlString(
      view,
      appState.dateRangeFrom,
      appState.dateRangeTo,
      {
        binSize: isHistogramMode ? binSizeSelect.value : undefined,
        dayFilter: isHistogramMode || isStats ? dayFilterSelect.value : undefined,
        highCutoff: isStats ? highCutoffSelect.value : undefined,
        lowCutoff: isStats ? lowCutoffSelect.value : undefined,
      },
    );
    const historyMethod = replace ? history.replaceState : history.pushState;
    historyMethod.call(history, { view }, "", url);

    // Re-enable all controls
    enableAllControls();
    syncRefreshButton(); // v8.0 (#89) — keep refresh disabled while a background refresh is in flight
    updateNavButtonStates();

    // STEP 5: Update button labels and visibility — after enableAllControls()
    // so the active major-view button's disabled (grey) state is preserved (#77)
    updateButtonLabels(view);

  } catch (err) {
    // STEP 4d: Error — show error-view
    waitingView.hide();
    hideAllDataPanels();
    hideSummaryCards();

    let message = err instanceof Error ? err.message : String(err);

    // Suggest browser refresh for timeout errors
    if (/timed out/i.test(message) || /abort/i.test(message)) {
      message +=
        "\n\nThis is likely a network timeout. Try clicking the browser's refresh button to retry.";
    }

    // Push error to history
    history.pushState(
      { error: true, errorMessage: message, view },
      "",
      window.location.pathname,
    );

    errorView.show(message);
    enableOnlyControls([]);
    errorViewCloseBtn.disabled = false;
  }
}

// ------------------------------------------------------------------
// Background refresh (design §10.3, v8.0 — #89)
// The database update runs in the background: the current view stays visible
// and interactive, "↻ refreshing ..." is shown in the status bar while the
// update runs, and the current view is re-rendered when it completes.
// ------------------------------------------------------------------
function syncRefreshButton(): void {
  refreshBtn.disabled = appState.refreshing;
}

async function runBackgroundRefresh(): Promise<void> {
  if (appState.refreshing) return; // ignore double triggers

  appState.refreshing = true;
  syncRefreshButton();
  refreshStatusEl.textContent = "\u21bb refreshing ...";
  refreshStatusEl.classList.add("visible");

  try {
    const res = await fetchWithTimeout("/api/refresh", 120_000, { method: "POST" });
    const result: { success: boolean; code: number; output: string; error: string } = await res.json();
    if (!result.success) {
      throw new Error(`Refresh failed (exit ${result.code}): ${result.error || result.output}`);
    }

    // Refresh the available-date bounds so the new data is selectable
    const datesRes = await fetchWithTimeout("/api/dates", 10_000);
    const dates: { min: string; max: string } = await datesRes.json();
    if (dates.min) {
      dateFromInput.min = dates.min;
      dateToInput.min = dates.min;
      appState.minAvailableDate = dates.min;
    }
    if (dates.max) {
      dateFromInput.max = dates.max;
      dateToInput.max = dates.max;
      appState.maxAvailableDate = dates.max;
    }
    updateNavButtonStates();

    // Re-render the current view so the new data is shown
    await setView(appState.activeView);
  } catch (err) {
    let message = err instanceof Error ? err.message : String(err);
    if (/timed out/i.test(message) || /abort/i.test(message)) {
      message +=
        "\n\nThis is likely a network timeout. Try clicking the browser's refresh button to retry.";
    }
    // Single error entry — Close → history.back() → popstate re-renders the view (design §7.1.1)
    history.pushState(
      { error: true, errorMessage: message, view: appState.activeView },
      "",
      window.location.pathname,
    );
    errorView.show(message);
    enableOnlyControls([]);
    errorViewCloseBtn.disabled = false;
  } finally {
    appState.refreshing = false;
    refreshStatusEl.classList.remove("visible");
    // Re-enable the refresh button unless the error overlay took over
    // (popstate's re-render re-enables controls after Close → back())
    if (!errorViewPanel.classList.contains("visible")) {
      refreshBtn.disabled = false;
    }
  }
}

// ------------------------------------------------------------------
// Button handlers — all route through setView
// ------------------------------------------------------------------

// Grid utility: opens the grid for the currently-selected view (chart→grid,
// histogram→histogram-grid, stats→stats-grid); in grid views the button reads
// `Back` and automatically returns to the view that opened the grid (#62)
viewToggleBtn.addEventListener("click", () => {
  const v = appState.activeView;
  if (v === "grid") setView("chart");
  else if (v === "histogram-grid") setView("histogram");
  else if (v === "stats-grid") setView("stats");
  else if (v === "chart") setView("grid");
  else if (v === "histogram") setView("histogram-grid");
  else setView("stats-grid"); // stats
});

// Series major-view button: switches to the Series (line chart) view.
// Disabled (grey) in chart views; hidden in grid and Select views (#62)
chartBtn.addEventListener("click", () => {
  if (appState.activeView === "chart") return; // disabled
  setView("chart");
});

// Histogram major-view button: switches to the Histogram view.
// Disabled (grey) in histogram views; hidden in grid and Select views (#62)
histogramToggleBtn.addEventListener("click", () => {
  if (appState.activeView === "histogram") return; // disabled
  setView("histogram");
});

// Stats major-view button: switches to the Stats view.
// Disabled (grey) in stats views; hidden in grid and Select views (#62)
statsBtn.addEventListener("click", () => {
  if (appState.activeView === "stats") return; // disabled
  setView("stats");
});

// Bin size change — re-render current histogram view
binSizeSelect.addEventListener("change", () => {
  if (appState.activeView === "histogram" || appState.activeView === "histogram-grid") {
    setView(appState.activeView);
  }
});

// Day filter change — re-render current histogram or stats view
dayFilterSelect.addEventListener("change", () => {
  const v = appState.activeView;
  if (v === "histogram" || v === "histogram-grid" || v === "stats" || v === "stats-grid") {
    setView(v);
  }
});

// Cutoff changes — re-render current stats view with new thresholds
highCutoffSelect.addEventListener("change", () => {
  const v = appState.activeView;
  if (v === "stats" || v === "stats-grid") setView(v);
});
lowCutoffSelect.addEventListener("change", () => {
  const v = appState.activeView;
  if (v === "stats" || v === "stats-grid") setView(v);
});

// CSV export — stateless action
exportCsvBtn.addEventListener("click", () => {
  const api = appState.activeView === "histogram-grid" ? getHistogramGridApi() : appState.rawDataGridApi;
  if (api) {
    const label = isDateRange() ? `${appState.dateRangeFrom}_to_${appState.dateRangeTo}` : appState.dateRangeTo;
    const prefix = appState.activeView === "histogram-grid" ? "deye-histogram-" : "deye-data-";
    api.exportDataAsCsv({
      fileName: `${prefix}${label}.csv`,
    });
  }
});

// Refresh button — background database refresh (design §10.3, v8.0 — #89)
refreshBtn.addEventListener("click", () => {
  void runBackgroundRefresh();
});

// Columns toggle — open (transient) or close (triggers data re-render)
columnsToggleBtn.addEventListener("click", () => {
  if (columnsViewPanel.classList.contains("visible")) {
    // Close columns panel — re-render with new column selection
    columnsToggleBtn.textContent = "\u2630 Select";
    columnsToggleBtn.title = "Select columns to display";
    columnsToggleBtn.classList.remove("active");
    saveSelectedColumnNames(appState.selectedColumnNames);
    setView(appState.activeView);
  } else {
    // Open columns panel — transient
    setView(appState.activeView, { columns: true });
  }
});

// Error close button — stateless, goes back in history
errorViewCloseBtn.addEventListener("click", () => {
  history.back();
});

// ------------------------------------------------------------------
// Handle browser back/forward
// ------------------------------------------------------------------
window.addEventListener("popstate", () => {
  const historyState = history.state as { error?: boolean; errorMessage?: string; view?: string; columns?: boolean } | null;

  if (historyState?.columns) {
    // Restore columns panel from history state — no data fetch
    setView((historyState.view as ViewMode) ?? appState.activeView, { columns: true, replace: true });
    return;
  }

  if (historyState?.error) {
    // Restore error-view from history state
    waitingView.hide();
    hideAllDataPanels();
    hideSummaryCards();
    let restoredMsg = historyState.errorMessage ?? "An unknown error occurred.";
    if (/timed out/i.test(restoredMsg) || /abort/i.test(restoredMsg)) {
      restoredMsg +=
        "\n\nThis is likely a network timeout. Try clicking the browser's refresh button to retry.";
    }
    errorView.show(restoredMsg);
    enableOnlyControls([]);
    errorViewCloseBtn.disabled = false;
    return;
  }

  // Normal restoration from URL — no double-push
  const urlState = getUrlState();
  appState.dateRangeFrom = urlState.dateFrom;
  appState.dateRangeTo = urlState.dateTo;
  dateFromInput.value = urlState.dateFrom;
  dateToInput.value = urlState.dateTo;
  if (urlState.binSize) {
    binSizeSelect.value = urlState.binSize;
  }
  if (urlState.dayFilter) {
    dayFilterSelect.value = urlState.dayFilter;
  }
  if (urlState.highCutoff) {
    highCutoffSelect.value = urlState.highCutoff;
  }
  if (urlState.lowCutoff) {
    lowCutoffSelect.value = urlState.lowCutoff;
  }
  updateNavButtonStates();

  setView(urlState.view, { replace: true });
});

// ------------------------------------------------------------------
// Wire date navigation and column toggle
// ------------------------------------------------------------------
wireDateNavigation(() => setView(appState.activeView));
wireAboutDialog(); // v9.5 — #110: About dialog (design §18) — stateless, independent of setView

// ------------------------------------------------------------------
// Theme (v9.7 — #111): dark mode toggle, persisted in localStorage.
// ------------------------------------------------------------------
function applyTheme(theme: ThemeMode): void {
  document.body.classList.toggle("dark", theme === "dark");
  const dark = theme === "dark";
  themeToggleBtn.textContent = dark ? "☀️ Light" : "🌙 Dark";
  themeToggleBtn.title = dark ? "Switch to light mode" : "Switch to dark mode";
  themeToggleBtn.setAttribute("aria-pressed", dark ? "true" : "false");
  // AG Grid theme follows the body class (design §19/#111)
  const gridContainers = document.querySelectorAll<HTMLElement>(".ag-theme-quartz, .ag-theme-quartz-dark");
  for (const el of Array.from(gridContainers)) {
    el.classList.toggle("ag-theme-quartz-dark", dark);
    el.classList.toggle("ag-theme-quartz", !dark);
  }
  // Redraw charts so Chart.js picks up dark-mode colors
  if (appState.rawDataChartInstance) {
    applyChartTheme(appState.rawDataChartInstance);
    appState.rawDataChartInstance.update("none");
  }
  for (const chart of getHistogramChartInstances()) {
    applyChartTheme(chart);
    chart.update("none");
  }
}

function initTheme(): void {
  applyTheme(getSavedTheme());
  themeToggleBtn.addEventListener("click", () => {
    const next: ThemeMode = document.body.classList.contains("dark") ? "light" : "dark";
    saveTheme(next);
    applyTheme(next);
  });
}

// ------------------------------------------------------------------
// Initialization
// ------------------------------------------------------------------
async function init(): Promise<void> {
  initTheme(); // v9.7 — #111 (before first render so chart/grid pick up theme)
  // Parse URL parameters
  const urlState = getUrlState();
  appState.activeView = urlState.view;
  appState.dateRangeFrom = urlState.dateFrom;
  appState.dateRangeTo = urlState.dateTo;
  dateFromInput.value = urlState.dateFrom;
  dateToInput.value = urlState.dateTo;
  if (urlState.binSize) {
    binSizeSelect.value = urlState.binSize;
  }
  if (urlState.dayFilter) {
    dayFilterSelect.value = urlState.dayFilter;
  }
  if (urlState.highCutoff) {
    highCutoffSelect.value = urlState.highCutoff;
  }
  if (urlState.lowCutoff) {
    lowCutoffSelect.value = urlState.lowCutoff;
  }

  // Show waiting-view synchronously before any async work — eliminates blank page.
  // setView() will call show() again (idempotent) once it starts its lifecycle.
  waitingView.show();
  waitingView.setText("Loading…");

  // Fetch metadata in parallel without blocking initial render
  const metadataPromises = [
    // Version badge (cosmetic — non-blocking)
    (async () => {
      try {
        const verRes = await fetchWithTimeout("/api/version", 5_000);
        const ver: { version: string } = await verRes.json();
        versionBadgeEl.textContent = `FE ${FRONTEND_VERSION} / BE ${ver.version}`;
      } catch {
        versionBadgeEl.textContent = `FE ${FRONTEND_VERSION} / BE ?`;
      }
    })(),
    // Column metadata (lazy-loaded in columns view if needed)
    (async () => {
      try {
        if (appState.columnMetadata.length === 0) {
          const colRes = await fetchWithTimeout("/api/columns", 10_000);
          appState.columnMetadata = await colRes.json();
        }
      } catch {
        // Continue without column metadata (fallback available)
      }
    })(),
    // Date bounds (load in background while rendering)
    (async () => {
      try {
        const datesRes = await fetchWithTimeout("/api/dates", 10_000);
        const dates: { min: string; max: string } = await datesRes.json();
        if (dates.min) {
          dateFromInput.min = dates.min;
          dateToInput.min = dates.min;
          appState.minAvailableDate = dates.min;
        }
        if (dates.max) {
          dateFromInput.max = dates.max;
          dateToInput.max = dates.max;
          appState.maxAvailableDate = dates.max;
        }
        updateNavButtonStates();
      } catch {
        // Continue without date bounds
      }
    })(),
  ];

  // Render initial view from URL immediately — don't wait for metadata
  await setView(urlState.view, { replace: true });

  // Load metadata in background after render
  Promise.allSettled(metadataPromises);
}

init();
