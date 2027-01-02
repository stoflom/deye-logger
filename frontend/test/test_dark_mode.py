#!/usr/bin/env python3
# Copyright 2026 C Lombard
# SPDX-License-Identifier: Apache-2.0

"""
Test script to verify dark mode and its localStorage persistence
(frontend-design.md v9.7, §19 — issue #111).

Covers:
  - #theme-toggle is in the title row (line 1 / .header-top-right)
  - Clicking switches to dark mode (body.dark, button label/aria-pressed)
  - Choice persisted in localStorage key 'deye_theme'
  - Choice restored after page reload and on other views (grid, stats)
  - Switching back to light mode also persists
  - Corrupt/absent localStorage value defaults to light

Usage:
  python3 test_dark_mode.py

Screenshots are saved to frontend/test/screenshots/
"""

import os
import sys
from selenium.webdriver.common.by import By

skill_path = "/home/stoflom/.pi/agent/skills/firefox-testing"
if skill_path not in sys.path:
    sys.path.append(skill_path)

from firefox_tester import FirefoxTester

from test_helpers import TestResult, guard

BASE_URL = "http://localhost:8090"
STORAGE_KEY = "deye_theme"
SCREENSHOT_DIR = os.path.join(os.path.dirname(__file__), "screenshots")
PAST_DAY = "2026-08-01"


def theme_state(tester: FirefoxTester) -> dict:
    return tester.execute_script(
        "const b = document.getElementById('theme-toggle');"
        "return {"
        "  dark: document.body.classList.contains('dark'),"
        "  bg: getComputedStyle(document.body).backgroundColor,"
        "  label: b ? b.textContent.trim() : '',"
        "  pressed: b ? b.getAttribute('aria-pressed') : null,"
        "  stored: localStorage.getItem('deye_theme'),"
        "  parent: b ? b.parentElement.className : '',"
        "  statusBg: getComputedStyle(document.querySelector('.status-bar')).backgroundColor,"
        "};"
    )


def load(tester: FirefoxTester, view: str = "chart") -> dict:
    tester.navigate(f"{BASE_URL}/?view={view}&date={PAST_DAY}")
    tester.wait(1)
    return theme_state(tester)


def main():
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    t = TestResult()

    with FirefoxTester(headless=True) as tester:
        # ── Test 1: default is light, toggle in title row ─────────────
        print("\n[Test 1] Default light; toggle present in title row")
        state = load(tester)
        t.check(state["dark"] is False, "starts in light mode")
        t.check(state["bg"] == "rgb(240, 244, 248)", f"light body background (got {state['bg']})")
        t.check(state["statusBg"] == "rgb(237, 242, 247)", f"light status-bar background (got {state['statusBg']})")
        t.check("header-top-right" in state["parent"], f"toggle in title-row right group (got '{state['parent']}')")
        t.check("Dark" in state["label"], f"toggle invites switching to Dark (got '{state['label']}')")
        t.check(state["pressed"] == "false", f"aria-pressed=false in light mode (got {state['pressed']})")
        t.check(state["stored"] is None, f"nothing stored initially (got {state['stored']})")

        # ── Test 2: click → dark, persisted ───────────────────────────
        print("\n[Test 2] Click toggle → dark mode, persisted in localStorage")
        tester.find_element(By.ID, "theme-toggle").click()
        tester.wait(1)
        state = theme_state(tester)
        t.check(state["dark"] is True, "body.dark applied")
        t.check(state["bg"] == "rgb(26, 32, 44)", f"dark body background (got {state['bg']})")
        t.check(state["statusBg"] == "rgb(45, 55, 72)", f"dark status-bar background is grey (got {state['statusBg']})")
        t.check("Light" in state["label"], f"toggle invites switching to Light (got '{state['label']}')")
        t.check(state["pressed"] == "true", f"aria-pressed=true in dark mode (got {state['pressed']})")
        t.check(state["stored"] == "dark", f"'dark' persisted in localStorage (got {state['stored']})")
        tester.screenshot(os.path.join(SCREENSHOT_DIR, "dark-mode-chart.png"))

        # ── Test 3: survives reload and applies to other views ────────
        print("\n[Test 3] Dark mode survives reload and other views")
        for view in ("chart", "grid", "stats"):
            state = load(tester, view)
            t.check(state["dark"] is True, f"dark mode active on reload of {view} view")
            t.check(state["stored"] == "dark", f"'dark' still stored on {view} view")
        tester.screenshot(os.path.join(SCREENSHOT_DIR, "dark-mode-stats.png"))

        # ── Test 4: switch back to light, persisted ───────────────────
        print("\n[Test 4] Click toggle → light mode, persisted")
        tester.find_element(By.ID, "theme-toggle").click()
        tester.wait(1)
        state = theme_state(tester)
        t.check(state["dark"] is False, "body.dark removed")
        t.check(state["stored"] == "light", f"'light' persisted in localStorage (got {state['stored']})")
        state = load(tester)
        t.check(state["dark"] is False, "light mode restored after reload")

        # ── Test 5: invalid stored value defaults to light ────────────
        print("\n[Test 5] Invalid stored value defaults to light")
        tester.execute_script("localStorage.setItem(arguments[0], arguments[1]);", STORAGE_KEY, "purple")
        state = load(tester)
        t.check(state["dark"] is False, "invalid stored theme → light mode")

        # ── Test 6: stats-grid + selection pane contrast in dark mode ──
        print("\n[Test 6] Stats-grid and selection pane readable in dark mode")
        tester.find_element(By.ID, "theme-toggle").click()
        tester.wait(1)
        tester.navigate(f"{BASE_URL}/?view=stats-grid&from=2026-07-27&to=2026-08-02")
        tester.wait_for_element(By.CSS_SELECTOR, ".stats-grid-table tbody tr", timeout=20)
        tester.wait(1)
        styles = tester.execute_script(
            "const th = document.querySelector('.stats-grid-table thead th');"
            "const firstTd = document.querySelector('.stats-grid-table tbody td');"
            "const numTd = document.querySelectorAll('.stats-grid-table tbody td')[2];"
            "return { thBg: getComputedStyle(th).backgroundColor, thColor: getComputedStyle(th).color,"
            "  thAlign: getComputedStyle(th).textAlign,"
            "  tdColor: getComputedStyle(firstTd).color, numColor: getComputedStyle(numTd).color,"
            "  dark: document.body.classList.contains('dark') };"
        )
        t.check(styles["dark"] is True, "dark mode active on stats-grid")
        t.check(styles["thBg"] == "rgb(26, 32, 44)", f"stats-grid header dark background (got {styles['thBg']})")
        t.check(styles["thColor"] == "rgb(226, 232, 240)", f"stats-grid header light text (got {styles['thColor']})")
        t.check(styles["thAlign"] == "left", f"first stats-grid heading left-justified (got {styles['thAlign']})")
        t.check(styles["tdColor"] == "rgb(226, 232, 240)", f"stats-grid name cell light text (got {styles['tdColor']})")
        t.check(styles["numColor"] == "rgb(226, 232, 240)", f"stats-grid numeric cell light text (got {styles['numColor']})")
        tester.screenshot(os.path.join(SCREENSHOT_DIR, "dark-mode-stats-grid.png"))
        # Open the column selection pane (☰ Select) from the stats-grid view
        tester.find_element(By.ID, "columns-toggle").click()
        tester.wait(1)
        pane = tester.execute_script(
            "const v = document.getElementById('columns-view');"
            "const h = document.querySelector('.columns-view-header h2');"
            "const l = document.querySelector('.columns-view-grid label');"
            "return { bg: getComputedStyle(v).backgroundColor,"
            "  hColor: h ? getComputedStyle(h).color : '',"
            "  lColor: l ? getComputedStyle(l).color : '' };"
        )
        t.check(pane["bg"] == "rgb(45, 55, 72)", f"selection pane dark grey background (got {pane['bg']})")
        t.check(pane["hColor"] == "rgb(226, 232, 240)", f"selection pane heading light text (got {pane['hColor']})")
        t.check(pane["lColor"] == "rgb(226, 232, 240)", f"selection pane label light text (got {pane['lColor']})")
        tester.screenshot(os.path.join(SCREENSHOT_DIR, "dark-mode-selection-pane.png"))

    return t.summary()


if __name__ == "__main__":
    sys.exit(guard(main))
