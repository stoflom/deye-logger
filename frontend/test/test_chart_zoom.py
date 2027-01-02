#!/usr/bin/env python3
# Copyright 2026 C Lombard
# SPDX-License-Identifier: Apache-2.0

"""
Test script to verify drag-to-zoom on the time-series chart
(frontend-design.md v9.7, §21 — issue #113).

Covers:
  - Zoom toolbar present with hint; Reset zoom button hidden initially
  - Drag on chart zooms X axis to the selected range
  - Reset zoom button becomes visible and restores the full range
  - Double-click on the chart also resets zoom

Usage:
  python3 test_chart_zoom.py

Screenshots are saved to frontend/test/screenshots/
"""

import os
import sys
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By

skill_path = "/home/stoflom/.pi/agent/skills/firefox-testing"
if skill_path not in sys.path:
    sys.path.append(skill_path)

from firefox_tester import FirefoxTester

from test_helpers import TestResult, guard

BASE_URL = "http://localhost:8090"
SCREENSHOT_DIR = os.path.join(os.path.dirname(__file__), "screenshots")
PAST_DAY = "2026-08-01"


def zoom_state(tester: FirefoxTester) -> dict:
    return tester.execute_script(
        "const c = document.getElementById('chart-canvas').__chartInstance;"
        "const x = c && c.options && c.options.scales && c.options.scales.x;"
        "const btn = document.getElementById('chart-zoom-reset');"
        "const hint = document.getElementById('chart-zoom-hint');"
        "return {"
        "  min: x ? x.min : null,"
        "  max: x ? x.max : null,"
        "  fullMin: c && c.__fullExtent ? c.__fullExtent.min : null,"
        "  fullMax: c && c.__fullExtent ? c.__fullExtent.max : null,"
        "  zoomed: !!(c && c.__zoomed),"
        "  btnVisible: btn ? getComputedStyle(btn).display !== 'none' : false,"
        "  hint: hint ? hint.textContent.trim() : '',"
        "};"
    )


def drag(tester: FirefoxTester, start_frac: float, end_frac: float) -> None:
    """Dispatch a drag selection on the chart canvas and window."""
    tester.execute_script(
        "const c = document.getElementById('chart-canvas');"
        "const r = c.getBoundingClientRect();"
        "const x1 = r.left + r.width * arguments[0];"
        "const x2 = r.left + r.width * arguments[1];"
        "const y = r.top + r.height * 0.5;"
        "const ev = (type, x, target) => target.dispatchEvent(new MouseEvent(type, {"
        "  bubbles: true, cancelable: true, button: 0, clientX: x, clientY: y"
        "}));"
        "ev('mousedown', x1, c);"
        "ev('mousemove', x2, window);"
        "ev('mouseup', x2, window);",
        start_frac, end_frac,
    )
    tester.wait(1)


def main():
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    t = TestResult()

    with FirefoxTester(headless=True) as tester:
        print(f"\n[Test 1] Initial state on {PAST_DAY} chart")
        tester.navigate(f"{BASE_URL}/?view=chart&date={PAST_DAY}")
        tester.wait_for_element(By.ID, "chart-canvas", timeout=20)
        tester.wait(2)
        state = zoom_state(tester)
        t.check(state["fullMin"] is not None, "chart instance exposes full range")
        t.check(state["min"] == state["fullMin"] and state["max"] == state["fullMax"],
                "chart starts at full range")
        t.check(state["zoomed"] is False, "not zoomed initially")
        t.check(state["btnVisible"] is False, "Reset zoom button hidden initially")
        t.check("Drag" in state["hint"], f"hint invites dragging (got '{state['hint']}')")

        # ── Test 2: drag to zoom ─────────────────────────────────────
        print("\n[Test 2] Drag on chart → X axis narrowed to selection")
        drag(tester, 0.25, 0.55)
        state = zoom_state(tester)
        t.check(state["zoomed"] is True, "chart marked as zoomed")
        t.check(state["min"] > state["fullMin"], f"x.min increased ({state['min']} > {state['fullMin']})")
        t.check(state["max"] < state["fullMax"], f"x.max decreased ({state['max']} < {state['fullMax']})")
        t.check(state["btnVisible"] is True, "Reset zoom button now visible")
        t.check("double-click" in state["hint"], f"hint mentions reset (got '{state['hint']}')")
        tester.screenshot(os.path.join(SCREENSHOT_DIR, "chart-zoomed.png"))

        # ── Test 3: Reset zoom button ────────────────────────────────
        print("\n[Test 3] Click Reset zoom → full range restored")
        tester.find_element(By.ID, "chart-zoom-reset").click()
        tester.wait(1)
        state = zoom_state(tester)
        t.check(state["zoomed"] is False, "zoom flag cleared")
        t.check(state["min"] == state["fullMin"] and state["max"] == state["fullMax"],
                "full X range restored")
        t.check(state["btnVisible"] is False, "Reset zoom button hidden again")

        # ── Test 4: double-click resets zoom ─────────────────────────
        print("\n[Test 4] Drag then double-click → full range restored")
        drag(tester, 0.4, 0.7)
        state = zoom_state(tester)
        t.check(state["zoomed"] is True, "second drag zoomed in")
        canvas = tester.find_element(By.ID, "chart-canvas")
        # skip the small drag threshold of dblclick's first click by clicking twice in place
        ActionChains(tester.driver).double_click(canvas).perform()
        tester.wait(1)
        state = zoom_state(tester)
        t.check(state["zoomed"] is False, "double-click cleared zoom")
        t.check(state["min"] == state["fullMin"] and state["max"] == state["fullMax"],
                "double-click restored full X range")

    return t.summary()


if __name__ == "__main__":
    sys.exit(guard(main))
