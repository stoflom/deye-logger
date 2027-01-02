#!/usr/bin/env python3
# Copyright 2026 C Lombard
# SPDX-License-Identifier: Apache-2.0

"""
Test script to verify the summary cards Max/Min/Latest mode cycle
(frontend-design.md v9.7, §20 — issues #99, #113).

Covers:
  - Per-card `.card-toggle` present on raw-data views (chart/grid)
  - Toggle always enabled (Min always available)
  - Click cycles today: Max → Min → Latest → Max
  - Shift+click applies the chosen mode to ALL cards
  - Previous days: cycle Max ↔ Min (Latest only for today; stored 'latest' displays Max)
  - Histogram view: no toggle rendered; card title tooltip says
    "Max average of {label}" (v9.4 — #103)
  - v9.4 (#103): headings are bare column labels — no mode prefix
  - Version badge shows FE 9.7.2

Fixture: three rows for TODAY are inserted into test_solar_data.db
(identified by fetch_timestamp='test-toggle-fixture' and removed in a
finally block — the test DB has no data for today otherwise):

  today 08:00  current_power=100  battery_soc=50   (soc min)
  today 09:00  current_power=250  battery_soc=75   (max)
  today 10:00  current_power=42   battery_soc=60   (power min / latest)

Usage:
  python3 test_summary_card_toggle.py

Screenshots are saved to frontend/test/screenshots/
"""

import os
import sqlite3
import sys
from datetime import date
from selenium.webdriver.common.action_chains import ActionChains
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
DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "test_solar_data.db"))
SN = "2602111624"
FIXTURE_MARKER = "test-toggle-fixture"
TODAY = date.today().isoformat()
PAST_DAY = "2026-08-01"  # single day with real data in the test DB
SCREENSHOT_DIR = os.path.join(os.path.dirname(__file__), "screenshots")
STORAGE_KEY = "deye_summary_card_modes"


def insert_fixture_rows() -> None:
    rows = [
        (f"{TODAY} 08:00:00", 100.0, 50.0),
        (f"{TODAY} 09:00:00", 250.0, 75.0),
        (f"{TODAY} 10:00:00", 42.0, 60.0),
    ]
    with sqlite3.connect(DB_PATH) as conn:
        for ts, power, soc in rows:
            conn.execute(
                "INSERT INTO inverter_telemetry"
                " (device_timestamp, fetch_timestamp, inverter_sn, complete, current_power, battery_soc)"
                " VALUES (?, ?, ?, 'Y', ?, ?)",
                (ts, FIXTURE_MARKER, SN, power, soc),
            )
        conn.commit()


def remove_fixture_rows() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM inverter_telemetry WHERE fetch_timestamp = ?", (FIXTURE_MARKER,))
        conn.commit()


def shift_click(tester: FirefoxTester, css: str) -> None:
    el = tester.find_element(By.CSS_SELECTOR, css)
    actions = ActionChains(tester.driver)
    actions.key_down(Keys.SHIFT).click(el).key_up(Keys.SHIFT).perform()


def card_state(tester: FirefoxTester) -> list[dict]:
    """All summary cards: {label, value, ts, toggle, mode, disabled, text}."""
    return tester.execute_script(
        "return Array.from(document.querySelectorAll('#summary-cards .summary-card')).map(c => {"
        "  const t = c.querySelector('.card-toggle');"
        "  return {"
        "    label: c.querySelector('.label') ? c.querySelector('.label').textContent.trim() : '',"
        "    value: c.querySelector('.value') ? c.querySelector('.value').textContent.trim() : '',"
        "    ts: c.children[c.children.length - 1] ? c.children[c.children.length - 1].textContent.trim() : '',"
        "    toggle: !!t,"
        "    text: t ? t.textContent.trim() : '',"
        "    mode: t ? t.dataset.mode : null,"
        "    disabled: t ? t.disabled : null,"
        "  };"
        "});"
    )


def cards_by_label(state: list[dict], label_part: str) -> dict | None:
    for c in state:
        if label_part.lower() in c["label"].lower():
            return c
    return None


def main():
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    t = TestResult()

    insert_fixture_rows()
    try:
        with FirefoxTester(headless=True) as tester:
            # ── Test 1: chart view, today — toggles enabled, Max mode ──
            print(f"\n[Test 1] Chart view, today ({TODAY}): toggles enabled, Max values")
            tester.navigate(f"{BASE_URL}/?view=chart&date={TODAY}")
            try:
                tester.wait_for_element(By.CSS_SELECTOR, "#summary-cards.visible .summary-card", timeout=20)
            except Exception:
                pass
            tester.screenshot(os.path.join(SCREENSHOT_DIR, "cards-toggle-today-max.png"))

            state = card_state(tester)
            t.check(len(state) >= 2, f"at least two summary cards (got {len(state)})")
            inv = cards_by_label(state, "Inverter Output")
            soc = cards_by_label(state, "SOC")
            t.check(inv is not None, "Inverter Output Power card present")
            t.check(soc is not None, "SOC card present")

            for name, c, val in [("inverter", inv, "250 W"), ("soc", soc, "75 %")]:
                if c:
                    t.check(c["toggle"], f"{name}: card carries a toggle")
                    t.check(c["toggle"] and c["mode"] == "max", f"{name}: toggle in Max mode (got {c['mode']})")
                    t.check(c["toggle"] and c["text"] == "Max", f"{name}: toggle label 'Max' (got '{c['text']}')")
                    t.check(c["toggle"] and c["disabled"] is False, f"{name}: toggle enabled for today")
                    t.check(c["value"] == val, f"{name}: Max value '{val}' (got '{c['value']}')")
                    t.check(not c["label"].startswith(("Max", "Min", "Latest")),
                            f"{name}: label is bare column name, no mode prefix (got '{c['label']}')")
                    t.check("09:00:00" in c["ts"], f"{name}: Max timestamp at 09:00 (got '{c['ts']}')")

            # ── Test 2: click cycles that card Max → Min ───────────────
            print("\n[Test 2] Click on inverter card → only that card shows Min")
            toggles = tester.find_elements(By.CSS_SELECTOR, "#summary-cards .card-toggle")
            toggles[0].click()
            tester.wait(1)

            state = card_state(tester)
            inv = cards_by_label(state, "Inverter Output")
            soc = cards_by_label(state, "SOC")
            if inv:
                t.check(inv["mode"] == "min", f"inverter switched to Min (got {inv['mode']})")
                t.check(inv["text"] == "Min", f"inverter toggle label 'Min' (got '{inv['text']}')")
                t.check(not inv["label"].startswith("Min"),
                        f"inverter label stays bare after switch (got '{inv['label']}')")
                t.check(inv["value"] == "42 W", f"inverter Min value '42 W' (got '{inv['value']}')")
                t.check("10:00:00" in inv["ts"], f"inverter Min timestamp at 10:00 (got '{inv['ts']}')")
            if soc:
                t.check(soc["mode"] == "max", f"SOC stays in Max mode (got {soc['mode']})")
                t.check(soc["value"] == "75 %", f"SOC still shows Max '75 %' (got '{soc['value']}')")
            tester.screenshot(os.path.join(SCREENSHOT_DIR, "cards-toggle-one-min.png"))

            # ── Test 3: second click on inverter Min → Latest ──────────
            print("\n[Test 3] Click inverter card again → Latest")
            tester.find_element(By.CSS_SELECTOR, "#summary-cards .summary-card:nth-child(1) .card-toggle").click()
            tester.wait(1)
            state = card_state(tester)
            inv = cards_by_label(state, "Inverter Output")
            if inv:
                t.check(inv["mode"] == "latest", f"inverter switched to Latest (got {inv['mode']})")
                t.check(inv["value"] == "42 W", f"inverter Latest value '42 W' (got '{inv['value']}')")
                t.check("10:00:00" in inv["ts"], f"inverter Latest timestamp at 10:00 (got '{inv['ts']}')")

            # Third click → back to Max
            tester.find_element(By.CSS_SELECTOR, "#summary-cards .summary-card:nth-child(1) .card-toggle").click()
            tester.wait(1)
            state = card_state(tester)
            inv = cards_by_label(state, "Inverter Output")
            if inv:
                t.check(inv["mode"] == "max", f"inverter back to Max after full cycle (got {inv['mode']})")
                t.check(inv["value"] == "250 W", f"inverter Max value restored '250 W' (got '{inv['value']}')")

            # ── Test 4: Shift+click switches ALL cards (Max→Min→Latest→Max) ──
            print("\n[Test 4] Shift+click cycles ALL cards Max → Min → Latest → Max")
            shift_click(tester, "#summary-cards .summary-card:nth-child(2) .card-toggle")
            tester.wait(1)
            state = card_state(tester)
            for name, val, ts in [
                ("inverter", "42 W", "10:00:00"),
                ("soc", "50 %", "08:00:00"),
            ]:
                c = cards_by_label(state, "Inverter Output" if name == "inverter" else "SOC")
                if c:
                    t.check(c["mode"] == "min", f"{name} switched to Min by Shift+click (got {c['mode']})")
                    t.check(c["value"] == val, f"{name} Min value '{val}' (got '{c['value']}')")
                    t.check(ts in c["ts"], f"{name} Min timestamp at {ts} (got '{c['ts']}')")
            tester.screenshot(os.path.join(SCREENSHOT_DIR, "cards-toggle-all-min.png"))

            shift_click(tester, "#summary-cards .summary-card:nth-child(2) .card-toggle")
            tester.wait(1)
            state = card_state(tester)
            for name, val in [("inverter", "42 W"), ("soc", "60 %")]:
                c = cards_by_label(state, "Inverter Output" if name == "inverter" else "SOC")
                if c:
                    t.check(c["mode"] == "latest", f"{name} switched to Latest by Shift+click (got {c['mode']})")
                    t.check(c["value"] == val, f"{name} Latest value '{val}' (got '{c['value']}')")
                    t.check("10:00:00" in c["ts"], f"{name} Latest timestamp at 10:00:00 (got '{c['ts']}')")
            tester.screenshot(os.path.join(SCREENSHOT_DIR, "cards-toggle-all-latest.png"))

            shift_click(tester, "#summary-cards .summary-card:nth-child(2) .card-toggle")
            tester.wait(1)
            state = card_state(tester)
            all_max = all(c["mode"] == "max" for c in state)
            t.check(all_max, f"all cards back to Max after third Shift+click (got {[c['mode'] for c in state]})")

            # ── Test 5: previous day — toggle enabled, Max ↔ Min only ──
            print(f"\n[Test 5] Previous day ({PAST_DAY}): toggle enabled (Max/Min), Latest unavailable")
            tester.navigate(f"{BASE_URL}/?view=chart&date={PAST_DAY}")
            try:
                tester.wait_for_element(By.CSS_SELECTOR, "#summary-cards.visible .summary-card", timeout=20)
            except Exception:
                pass
            state = card_state(tester)
            t.check(len(state) >= 1, f"summary cards rendered for past day (got {len(state)})")
            if state:
                t.check(all(c["toggle"] for c in state), "toggles rendered on past-day cards")
                t.check(all(c["disabled"] is False for c in state), "all toggles enabled on past day (Min available)")
                t.check(all(c["mode"] == "max" for c in state), "all cards in Max mode on past day")
                t.check(all(not c["label"].startswith(("Max", "Min", "Latest")) for c in state),
                        "labels are bare column names (no mode prefix) on past day")
                first_mode = cards_by_label(state, "Inverter Output")["value"]
                tester.find_element(By.CSS_SELECTOR, "#summary-cards .summary-card:nth-child(1) .card-toggle").click()
                tester.wait(1)
                state = card_state(tester)
                inv = cards_by_label(state, "Inverter Output")
                t.check(inv["mode"] == "min", f"past-day click cycles to Min (got {inv['mode']})")
                t.check(inv["value"] != first_mode, "past-day Min value differs from Max")
                tester.find_element(By.CSS_SELECTOR, "#summary-cards .summary-card:nth-child(1) .card-toggle").click()
                tester.wait(1)
                state = card_state(tester)
                inv = cards_by_label(state, "Inverter Output")
                t.check(inv["mode"] == "max", f"past-day second click cycles back to Max, no Latest (got {inv['mode']})")
            tester.screenshot(os.path.join(SCREENSHOT_DIR, "cards-toggle-past-min.png"))

            # ── Test 6: histogram view, today — no toggle ─────────────
            print(f"\n[Test 6] Histogram view, today ({TODAY}): no toggle")
            tester.navigate(f"{BASE_URL}/?view=histogram&date={TODAY}")
            try:
                tester.wait_for_element(By.CSS_SELECTOR, "#histogram-view.visible", timeout=20)
            except Exception:
                pass
            try:
                toggles = tester.find_elements(By.CSS_SELECTOR, "#summary-cards .card-toggle", timeout=3)
            except Exception:
                toggles = []
            t.check(len(toggles) == 0, f"no card-toggle in histogram view (got {len(toggles)})")

            # v9.4 (#103): histogram headings are bare; the "Max Average"
            # wording lives in the native title tooltip
            hist_titles = tester.execute_script(
                "return Array.from(document.querySelectorAll('#summary-cards .summary-card'))"
                ".map(c => c.title || '');")
            non_empty = [s for s in (hist_titles or []) if s]
            t.check(len(non_empty) > 0, f"histogram cards carry title tooltips (got {hist_titles})")
            t.check(all(s.startswith("Max average of ") for s in non_empty),
                    f"histogram tooltips say 'Max average of …' (got {non_empty})")

            # ── Test 7: grid view, today — cycle works ────────────────
            print(f"\n[Test 7] Grid view, today ({TODAY}): click switches to Min")
            tester.navigate(f"{BASE_URL}/?view=grid&date={TODAY}")
            try:
                tester.wait_for_element(By.CSS_SELECTOR, "#summary-cards.visible .summary-card", timeout=20)
            except Exception:
                pass
            state = card_state(tester)
            t.check(all(c["mode"] == "max" for c in state), "grid cards in Max mode (standing setting; all Max so far)")
            if state:
                toggles = tester.find_elements(By.CSS_SELECTOR, "#summary-cards .card-toggle")
                t.check(toggles[0].get_attribute("disabled") is None, "grid toggle enabled for today")
                toggles[0].click()
                tester.wait(1)
                state = card_state(tester)
                first = state[0]
                t.check(first["mode"] == "min", f"grid card 1 switched to Min (got {first['mode']})")
                if "Inverter Output" in first["label"]:
                    t.check(first["value"] == "42 W", f"grid inverter Min '42 W' (got '{first['value']}')")

            # ── Test 8: version badge ─────────────────────────────────
            print("\n[Test 8] Version badge shows FE 9.7.2")
            badge = tester.find_element(By.ID, "version-badge").text
            t.check("FE 9.7.2" in badge, f"version badge shows 'FE 9.7.2' (got '{badge}')")

    finally:
        remove_fixture_rows()

    # ── Summary ─────────────────────────────────────────────────────
    return t.summary()


if __name__ == "__main__":
    sys.exit(guard(main))
