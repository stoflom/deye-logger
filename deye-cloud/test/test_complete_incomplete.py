#!/usr/bin/env python3
# Copyright 2026 C Lombard
# SPDX-License-Identifier: Apache-2.0

"""Incomplete data completion tests for deye-logger.py (design §12.4, #104).

Self-contained: sets dummy credentials, uses a temporary database, and mocks
the history fetch — never touches the real .env or the production database.
Verifies the fill-only completion semantics of the -ci/--complete-incomplete
pass (§7.6): NULL fields are filled from re-fetched history data, existing
values are never overwritten, `complete` is recomputed, and the pass is
idempotent.

Run with:
    python3 deye-cloud/test/test_complete_incomplete.py
"""
import os
import sys
import tempfile
import sqlite3
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.normpath(os.path.join(HERE, "..", "deye-logger.py"))

# Dummy credentials so the module-level credential check passes on import.
# load_dotenv() does not override existing env vars, so these win over .env.
for var in ("DEYE_APP_ID", "DEYE_APP_SECRET", "DEYE_EMAIL", "DEYE_PASSWORD", "DEYE_INVERTER_SN"):
    os.environ.setdefault(var, "test")

# Load the ingestion functions without running the pipeline.
ns = {"__file__": SCRIPT}
with open(SCRIPT) as f:
    src = f.read().split('if __name__')[0]
exec(compile(src, SCRIPT, "exec"), ns)

EXPECTED_FIELDS = ns["EXPECTED_FIELDS"]
HISTORY_FIELD_MAP = ns["HISTORY_FIELD_MAP"]
parse_history_response = ns["parse_history_response"]
save_records = ns["save_records"]
init_database = ns["init_database"]
complete_incomplete_records = ns["complete_incomplete_records"]

# The 5 fields that were missing in the real-world #104 case
# (one failed history-API batch call on 2026-10-21).
MISSING_FIELDS = ["daily_grid_feed_in", "daily_energy_purchased", "load_voltage",
                  "grid_current", "external_ct_power"]

COL_TO_API = {v: k for k, v in HISTORY_FIELD_MAP.items()}

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        print(f"  PASS: {name}")
        PASSED += 1
    else:
        print(f"  FAIL: {name} {detail}")
        FAILED += 1


def col_value(col):
    """Distinct deterministic value per column."""
    return 100.0 + EXPECTED_FIELDS.index(col)


def make_history_entry(epoch, cols):
    """Builds a /v1.0/device/history entry for the given DB columns."""
    items = [{"key": COL_TO_API[col], "value": f"{val}"} for col, val in cols.items()]
    return {"time": str(epoch), "itemList": items}


def epoch_for(ts):
    """Epoch for a 'YYYY-MM-DD HH:MM:SS' string (local tz round-trips)."""
    return int(datetime.strptime(ts, '%Y-%m-%d %H:%M:%S').timestamp())


def read_row(db_path, ts):
    cols = ", ".join(EXPECTED_FIELDS)
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        f"SELECT complete, fetch_timestamp, {cols} FROM inverter_telemetry "
        f"WHERE device_timestamp = ?", (ts,)).fetchone()
    conn.close()
    if row is None:
        return None
    complete, fetch_ts = row[0], row[1]
    return {"complete": complete, "fetch_ts": fetch_ts,
            "values": dict(zip(EXPECTED_FIELDS, row[2:]))}


def setup_db(rows):
    """Creates a temp DB and stores (ts, cols) rows via the real save path."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db_path = tmp.name
    ns["DB_NAME"] = db_path
    init_database()
    for ts, cols in rows:
        recs = parse_history_response([make_history_entry(epoch_for(ts), cols)])
        save_records(recs)
    return db_path


def all_cols(**overrides):
    return {**{col: col_value(col) for col in EXPECTED_FIELDS}, **overrides}


def incomplete_cols():
    return {k: v for k, v in all_cols().items() if k not in MISSING_FIELDS}


class HistoryMock:
    """Patches ns['fetch_historical_range'] and records every call."""

    def __init__(self, entries):
        self.calls = []
        self.entries = entries

    def __call__(self, token, start_date, end_date):
        self.calls.append((start_date, end_date))
        return self.entries

    def __enter__(self):
        self._orig = ns["fetch_historical_range"]
        ns["fetch_historical_range"] = self
        return self

    def __exit__(self, *exc):
        ns["fetch_historical_range"] = self._orig
        return False


def test_fill_null_fields():
    print("--- Test 1: fill NULL fields from mocked history ---")
    ts_inc = "2026-10-21 00:01:59"
    ts_full = "2026-10-21 00:03:59"
    db_path = setup_db([(ts_inc, incomplete_cols()), (ts_full, all_cols())])

    inc_before = read_row(db_path, ts_inc)
    full_before = read_row(db_path, ts_full)
    check("incomplete row stored complete='N'", inc_before["complete"] == "N",
          f"got {inc_before['complete']}")
    check("incomplete row has 5 NULL fields",
          all(inc_before["values"][c] is None for c in MISSING_FIELDS))
    check("complete row stored complete='Y'", full_before["complete"] == "Y",
          f"got {full_before['complete']}")

    # fetch_timestamp has 1s granularity — set a known stale value so the
    # update on completion is observable (same caveat as test_data_capture).
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE inverter_telemetry SET fetch_timestamp='2026-10-21 00:00:00' "
                 "WHERE device_timestamp=?", (ts_inc,))
    conn.commit()
    conn.close()
    inc_before = read_row(db_path, ts_inc)
    check("stale fetch_timestamp seeded", inc_before["fetch_ts"] == "2026-10-21 00:00:00")

    with HistoryMock([
        make_history_entry(epoch_for(ts_inc), all_cols()),
        # Complete row's timestamp with a DIFFERENT value: must be ignored.
        make_history_entry(epoch_for(ts_full), all_cols(total_energy=999.0)),
    ]) as mock:
        completed = complete_incomplete_records("fake-token")

    check("one day fetched from history API", len(mock.calls) == 1, f"got {len(mock.calls)}")
    inc_after = read_row(db_path, ts_inc)
    check("returned completed count is 1", completed == 1, f"got {completed}")
    for c in MISSING_FIELDS:
        check(f"{c} filled from history", inc_after["values"][c] == col_value(c),
              f"got {inc_after['values'][c]}")
    unchanged = all(inc_after["values"][c] == inc_before["values"][c]
                    for c in EXPECTED_FIELDS if c not in MISSING_FIELDS)
    check("existing 40 values untouched", unchanged)
    check("row now complete='Y'", inc_after["complete"] == "Y",
          f"got {inc_after['complete']}")
    check("fetch_timestamp updated", inc_after["fetch_ts"] != inc_before["fetch_ts"],
          f"got {inc_after['fetch_ts']}")

    full_after = read_row(db_path, ts_full)
    check("complete='Y' row never touched",
          all(full_after["values"][c] == full_before["values"][c] for c in EXPECTED_FIELDS))
    os.unlink(db_path)


def test_api_data_still_incomplete():
    print("--- Test 2: API data still missing a field ---")
    ts_inc = "2026-10-22 12:00:00"
    db_path = setup_db([(ts_inc, incomplete_cols())])
    before = read_row(db_path, ts_inc)

    with HistoryMock([make_history_entry(epoch_for(ts_inc), incomplete_cols())]) as mock:
        completed = complete_incomplete_records("fake-token")
    # API still lacks the 5 fields — only returns the 40 known ones.

    after = read_row(db_path, ts_inc)
    check("one day fetched from history API", len(mock.calls) == 1, f"got {len(mock.calls)}")
    check("returned completed count is 0", completed == 0, f"got {completed}")
    check("row still complete='N'", after["complete"] == "N", f"got {after['complete']}")
    check("missing fields still NULL",
          all(after["values"][c] is None for c in MISSING_FIELDS))
    unchanged = all(after["values"][c] == before["values"][c] for c in EXPECTED_FIELDS)
    check("existing values untouched", unchanged)
    check("fetch_timestamp untouched", after["fetch_ts"] == before["fetch_ts"])
    os.unlink(db_path)


def test_no_data_from_api():
    print("--- Test 3: history API returns no data ---")
    ts_inc = "2026-10-23 08:00:00"
    db_path = setup_db([(ts_inc, incomplete_cols())])
    before = read_row(db_path, ts_inc)

    with HistoryMock([]) as mock:
        completed = complete_incomplete_records("fake-token")

    after = read_row(db_path, ts_inc)
    check("one day fetched from history API", len(mock.calls) == 1, f"got {len(mock.calls)}")
    check("returned completed count is 0", completed == 0, f"got {completed}")
    check("row left intact (complete='N')", after["complete"] == "N")
    unchanged = all(after["values"][c] == before["values"][c] for c in EXPECTED_FIELDS)
    check("existing values untouched", unchanged)
    os.unlink(db_path)


def test_idempotent():
    print("--- Test 4: idempotency (second run makes no API calls) ---")
    ts_inc = "2026-10-24 09:00:00"
    db_path = setup_db([(ts_inc, incomplete_cols())])

    # First run repairs the row.
    with HistoryMock([make_history_entry(epoch_for(ts_inc), all_cols())]):
        completed = complete_incomplete_records("fake-token")
    check("first run completes the row", completed == 1, f"got {completed}")
    check("row is complete='Y' after repair",
          read_row(db_path, ts_inc)["complete"] == "Y")

    # Second run: nothing incomplete, so no API call at all.
    with HistoryMock([]) as mock:
        completed = complete_incomplete_records("fake-token")
    check("second run reports 0 completed", completed == 0, f"got {completed}")
    check("second run makes no history API calls", len(mock.calls) == 0,
          f"got {len(mock.calls)}")
    os.unlink(db_path)


def test_no_incomplete_rows():
    print("--- Test 5: no incomplete rows -> early exit ---")
    db_path = setup_db([("2026-10-25 10:00:00", all_cols())])

    with HistoryMock([]) as mock:
        completed = complete_incomplete_records("fake-token")

    check("completed count is 0", completed == 0, f"got {completed}")
    check("no history API calls made", len(mock.calls) == 0, f"got {len(mock.calls)}")
    os.unlink(db_path)


def main():
    print("=" * 48)
    print("Deye Cloud — Incomplete Data Completion Tests")
    print("=" * 48)
    test_fill_null_fields()
    test_api_data_still_incomplete()
    test_no_data_from_api()
    test_idempotent()
    test_no_incomplete_rows()
    print()
    print("=" * 48)
    print(f"Results: {PASSED} passed, {FAILED} failed")
    print("=" * 48)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
