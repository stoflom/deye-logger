#!/usr/bin/env python3
# Copyright 2026 C Lombard
# SPDX-License-Identifier: Apache-2.0

"""
Test script to verify the About dialog (frontend-design.md v9.5, §18 —
issue #110): the `ℹ About` button in the title bar and the `#about-view`
modal overlay with copyright, Apache-2.0 summary and full-licence-text
toggle.

Covers:
  - #about-btn present, visible and enabled in every view (chart, grid,
    histogram, stats and their grid variants)
  - Clicking it opens #about-view with the copyright line
    ("Copyright © 2026 C Lombard") and the Apache-2.0 summary
  - The full licence text is hidden initially; the toggle button reveals
    it (contains "TERMS AND CONDITIONS" — the LICENCE.txt body inlined
    at build time) and flips its label to "Hide full licence text"
  - Closing resets the toggle to the hidden/Show state
  - Dismissal via Close button, Escape key and backdrop click
  - Clicking inside the card does NOT dismiss
  - The dialog is stateless: opening/closing does not change the URL or
    the visible content panel (design §18.2, §18.5)
  - Button placement: title-row right corner (.header-top-right, v9.6)
  - Version badge shows FE 9.7.3

Usage:
  python3 test_about_button.py

Requires the app server running against the test database:
  bash backend/start.sh -d test_solar_data.db

Screenshots are saved to frontend/test/screenshots/
"""

import os
import sys

from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys

# Add the skill directory to sys.path to allow importing
skill_path = "/home/stoflom/.pi/agent/skills/firefox-testing"
if skill_path not in sys.path:
    sys.path.append(skill_path)

from firefox_tester import FirefoxTester

from test_helpers import TestResult, guard

# ── Configuration ───────────────────────────────────────────────────
BASE_URL = "http://localhost:8090"
TEST_DATE = "2026-07-27"  # Date with actual data in test_solar_data.db
SCREENSHOT_DIR = os.path.join(os.path.dirname(__file__), "screenshots")

# Views in which the About button must be visible (design §18.2:
# "always visible and enabled in every view")
ALL_VIEWS = [
    ("chart", f"?view=chart&date={TEST_DATE}"),
    ("grid", f"?view=grid&date={TEST_DATE}"),
    ("histogram", f"?view=histogram&date={TEST_DATE}"),
    ("histogram-grid", f"?view=histogram-grid&date={TEST_DATE}"),
    ("stats", f"?view=stats&date={TEST_DATE}"),
    ("stats-grid", f"?view=stats-grid&date={TEST_DATE}"),
]


def visible(t: FirefoxTester, css: str) -> bool:
    try:
        return t.is_element_visible(By.CSS_SELECTOR, css, timeout=3)
    except Exception:
        return False


def main():
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    t = TestResult()

    with FirefoxTester(headless=True) as tester:
        # ── Test 1: button visible + enabled in every view ──────────
        for view_name, query in ALL_VIEWS:
            print(f"\n[Test 1] About button in {view_name} view")
            tester.navigate(f"{BASE_URL}/{query}")
            try:
                tester.wait_for_element(By.ID, "version-badge", timeout=20)
            except Exception:
                pass
            btn = tester.find_element(By.ID, "about-btn", timeout=10)
            t.check(visible(tester, "#about-btn"), f"#{view_name}: #about-btn visible")
            t.check(btn.get_attribute("disabled") is None, f"#{view_name}: #about-btn enabled")
            t.check("About" in btn.text, f"#{view_name}: button label contains 'About' (got '{btn.text}')")

        # ── Test 2: opening the dialog ───────────────────────────────
        print("\n[Test 2] Open dialog — content checks")
        tester.navigate(f"{BASE_URL}/?view=chart&date={TEST_DATE}")
        tester.wait_for_element(By.ID, "version-badge", timeout=20)
        t.check(not visible(tester, "#about-view"), "dialog hidden before click")
        tester.find_element(By.ID, "about-btn").click()
        t.check(visible(tester, "#about-view"), "dialog visible after clicking #about-btn")

        copyright_text = tester.find_element(By.CSS_SELECTOR, ".about-copyright").text
        t.check(
            copyright_text.strip() == "Copyright © 2026 C Lombard",
            f"copyright line correct (got '{copyright_text.strip()}')",
        )
        summary = tester.find_element(By.CSS_SELECTOR, ".about-licence-summary").text
        t.check("Apache License, Version 2.0" in summary, "summary mentions Apache License 2.0")
        t.check("AS IS" in summary, "summary carries the AS-IS no-warranty disclaimer")

        # Full licence text hidden initially
        t.check(
            not visible(tester, "#about-licence-text"),
            "full licence text hidden before toggle",
        )
        licence_btn = tester.find_element(By.ID, "about-licence-btn")
        t.check(
            licence_btn.text.strip() == "Show full licence text",
            f"toggle label is 'Show full licence text' (got '{licence_btn.text.strip()}')",
        )

        tester.screenshot(os.path.join(SCREENSHOT_DIR, "about-dialog.png"))

        # ── Test 3: full licence text toggle ─────────────────────────
        print("\n[Test 3] Full licence text toggle")
        licence_btn.click()
        t.check(visible(tester, "#about-licence-text"), "full licence text visible after toggle")
        licence_text = tester.find_element(By.ID, "about-licence-text").text
        t.check("TERMS AND CONDITIONS" in licence_text, "licence text contains the Apache-2.0 terms")
        t.check("Apache License" in licence_text, "licence text mentions Apache License")
        t.check(len(licence_text) > 5000, f"licence text is the full text (got {len(licence_text)} chars)")
        t.check(
            tester.find_element(By.ID, "about-licence-btn").text.strip() == "Hide full licence text",
            "toggle label flips to 'Hide full licence text'",
        )

        # Toggling again hides it
        tester.find_element(By.ID, "about-licence-btn").click()
        t.check(not visible(tester, "#about-licence-text"), "full licence text hidden after second toggle")

        # ── Test 4: dismissal via Close button + toggle reset ────────
        print("\n[Test 4] Dismissal — Close button")
        tester.find_element(By.ID, "about-licence-btn").click()  # show text again
        tester.find_element(By.ID, "about-close-btn").click()
        t.check(not visible(tester, "#about-view"), "dialog hidden after Close")

        # Reopen — toggle must be reset to hidden/Show (design §18.4)
        tester.find_element(By.ID, "about-btn").click()
        t.check(visible(tester, "#about-view"), "dialog re-opened")
        t.check(
            not visible(tester, "#about-licence-text"),
            "full licence text hidden again on re-open (toggle reset)",
        )
        t.check(
            tester.find_element(By.ID, "about-licence-btn").text.strip() == "Show full licence text",
            "toggle label reset to 'Show full licence text' on re-open",
        )

        # ── Test 5: dismissal via Escape ─────────────────────────────
        print("\n[Test 5] Dismissal — Escape key")
        tester.driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
        t.check(not visible(tester, "#about-view"), "dialog hidden after Escape")

        # ── Test 6: dismissal via backdrop click ─────────────────────
        print("\n[Test 6] Dismissal — backdrop click")
        tester.find_element(By.ID, "about-btn").click()
        t.check(visible(tester, "#about-view"), "dialog re-opened for backdrop test")
        # Click the very top-left corner of the viewport — the backdrop,
        # outside the centred card
        tester.driver.execute_script(
            "const el = document.elementFromPoint(5, 5);"
            "if (el) el.dispatchEvent(new MouseEvent('click', {bubbles: true}));"
        )
        t.check(not visible(tester, "#about-view"), "dialog hidden after backdrop click")

        # ── Test 7: click inside the card does NOT dismiss ───────────
        print("\n[Test 7] Card click does not dismiss")
        tester.find_element(By.ID, "about-btn").click()
        tester.find_element(By.CSS_SELECTOR, ".about-content").click()
        t.check(visible(tester, "#about-view"), "dialog still visible after clicking inside the card")
        tester.find_element(By.ID, "about-close-btn").click()

        # ── Test 8: stateless — URL and panel unchanged ──────────────
        print("\n[Test 8] Stateless behaviour")
        url_before = tester.get_url()
        panel_before = tester.driver.execute_script(
            "return document.querySelector('.content-panel.visible')?.id ?? null;"
        )
        tester.find_element(By.ID, "about-btn").click()
        tester.find_element(By.ID, "about-close-btn").click()
        t.check(tester.get_url() == url_before, "URL unchanged after open/close (stateless)")
        panel_after = tester.driver.execute_script(
            "return document.querySelector('.content-panel.visible')?.id ?? null;"
        )
        t.check(
            panel_before == panel_after == "raw-data-chart-view",
            f"chart panel still the visible content panel (before={panel_before}, after={panel_after})",
        )

        # ── Test 9: placement — title row, right corner (v9.6) ──────
        print("\n[Test 9] Button placement (title row, right corner)")
        placement = tester.driver.execute_script(
            "const btn = document.getElementById('about-btn');"
            "const group = btn.closest('.header-top-right');"
            "const headerTop = btn.closest('.header-top');"
            "const major = group ? group.querySelector('.major-view-buttons') : null;"
            "return {"
            "  inHeaderTop: !!headerTop,"
            "  inRightGroup: !!group,"
            "  groupHasMajor: !!major,"
            "  gap: group ? getComputedStyle(group).columnGap : null,"
            "  btnIsLast: group ? group.lastElementChild === btn : false,"
            "};"
        )
        t.check(placement["inHeaderTop"], "About button is in the title row (.header-top)")
        t.check(placement["inRightGroup"], "About button is in the .header-top-right group")
        t.check(placement["groupHasMajor"], "the group also holds the major-view buttons")
        t.check(placement["btnIsLast"], "About button is the right-most element of the group")
        t.check(placement["gap"] == "24px", f"wider gap between view selectors and About (got '{placement['gap']}')")

        # ── Test 10: version badge ──────────────────────────────────
        print("\n[Test 10] Version badge")
        badge = tester.find_element(By.ID, "version-badge").text
        t.check("FE 9.7.3" in badge, f"version badge shows FE 9.7.3 (got '{badge}')")

        # Test 11: dark-theme contrast (v9.7.3, #111 follow-up)
        print("Dark theme: About dialog text contrast")
        tester.find_element(By.ID, "theme-toggle").click()
        tester.wait(1)
        tester.find_element(By.ID, "about-btn").click()
        tester.find_element(By.ID, "about-licence-btn").click()
        tester.wait(1)
        dark = tester.driver.execute_script(
            "const cs = (sel) => getComputedStyle(document.querySelector(sel));"
            "return {"
            "  panelBg: cs('.about-content').backgroundColor,"
            "  h2: cs('.about-content h2').color,"
            "  copyright: cs('.about-copyright').color,"
            "  summary: cs('.about-licence-summary').color,"
            "  btnBg: cs('.about-actions button').backgroundColor,"
            "  btnColor: cs('.about-actions button').color,"
            "  preBg: cs('#about-licence-text').backgroundColor,"
            "  preColor: cs('#about-licence-text').color,"
            "  dark: document.body.classList.contains('dark') };"
        )
        t.check(dark["dark"] is True, "dark mode active for About contrast check")
        t.check(dark["panelBg"] == "rgb(45, 55, 72)", f"dark About panel background (got {dark['panelBg']})")
        t.check(dark["h2"] == "rgb(247, 250, 252)", f"dark About heading light text (got {dark['h2']})")
        t.check(dark["copyright"] == "rgb(247, 250, 252)", f"dark About copyright light text (got {dark['copyright']})")
        t.check(dark["summary"] == "rgb(203, 213, 224)", f"dark About summary light text (got {dark['summary']})")
        t.check(dark["btnBg"] == "rgb(74, 85, 104)", f"dark About button grey background (got {dark['btnBg']})")
        t.check(dark["btnColor"] == "rgb(247, 250, 252)", f"dark About button light text (got {dark['btnColor']})")
        t.check(dark["preBg"] == "rgb(26, 32, 44)", f"dark licence text dark background (got {dark['preBg']})")
        t.check(dark["preColor"] == "rgb(226, 232, 240)", f"dark licence text light text (got {dark['preColor']})")
        tester.screenshot(os.path.join(SCREENSHOT_DIR, "about-dark-mode.png"))
        tester.find_element(By.ID, "about-close-btn").click()
        tester.find_element(By.ID, "theme-toggle").click()  # restore light mode

    finish_code = t.summary()
    sys.exit(finish_code)


if __name__ == "__main__":
    guard(main)
