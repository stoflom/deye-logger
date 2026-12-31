#!/usr/bin/env python3
# Copyright 2026 C Lombard
# SPDX-License-Identifier: Apache-2.0

"""Metadata-only -m/-u semantics tests for deye-logger.py (design §12.6, #106).

Self-contained: sets dummy credentials, uses a temporary database, and never
touches the network, the real .env, or the production database. Verifies the
rationalized -m/-u semantics: both are metadata-only (no latest/history fetch,
no gap scan), -m checks without writes, -u updates, and versions are reported
from telemetry_text.
"""
import os
import sys
import tempfile
import sqlite3
import io
import contextlib

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.normpath(os.path.join(HERE, "..", "deye-logger.py"))

# Dummy credentials so the module-level credential check passes on import.
for var in ("DEYE_APP_ID", "DEYE_APP_SECRET", "DEYE_EMAIL", "DEYE_PASSWORD", "DEYE_INVERTER_SN"):
    os.environ.setdefault(var, "test")

# Load the ingestion functions without running the pipeline.
ns = {"__file__": SCRIPT}
with open(SCRIPT) as f:
    src = f.read().split('if __name__')[0]
exec(compile(src, SCRIPT, "exec"), ns)

init_database = ns["init_database"]
populate_column_metadata = ns["populate_column_metadata"]
compare_column_metadata = ns["compare_column_metadata"]
run_metadata_pass = ns["run_metadata_pass"]
HISTORY_FIELD_MAP = ns["HISTORY_FIELD_MAP"]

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


class CallCounter:
    def __init__(self, ret=None):
        self.calls = []
        self.ret = ret

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.ret


def setup_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db_path = tmp.name
    ns["DB_NAME"] = db_path
    init_database()
    return db_path


def seed_metadata(db_path, measure_points):
    """Populate column_metadata so it matches the given catalog."""
    populate_column_metadata("fake-token", list(measure_points))


def meta_snapshot(db_path):
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT column_name, api_field_code, display_label, unit "
        "FROM column_metadata ORDER BY column_name").fetchall()
    conn.close()
    return rows


def seed_versions(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT OR REPLACE INTO telemetry_text (api_key, value, updated_at) VALUES (?,?,?)",
                 ("MAIN", "9028-1727", "2026-12-01 00:00:00"))
    conn.execute("INSERT OR REPLACE INTO telemetry_text (api_key, value, updated_at) VALUES (?,?,?)",
                 ("HMI", "0000-C381", "2026-12-01 00:00:00"))
    conn.execute("INSERT OR REPLACE INTO telemetry_text (api_key, value, updated_at) VALUES (?,?,?)",
                 ("ProtocolVersion", "1.0", "2026-12-01 00:00:00"))
    conn.commit()
    conn.close()


# A catalog that matches the current known mapping (all known aliases present).
BASE_CATALOG = sorted(set(HISTORY_FIELD_MAP.keys()))


def patch_data_paths():
    """Patch data-fetching functions to assert -m/-u never touch them."""
    orig = {
        "fetch_latest_data": ns["fetch_latest_data"],
        "scan_and_fix_time_gaps": ns["scan_and_fix_time_gaps"],
        "fetch_historical_range": ns["fetch_historical_range"],
        "save_records": ns["save_records"],
    }
    counters = {
        "fetch_latest_data": CallCounter(ret=None),
        "scan_and_fix_time_gaps": CallCounter(ret=0),
        "fetch_historical_range": CallCounter(ret=[]),
        "save_records": CallCounter(ret=0),
    }
    for k, c in counters.items():
        ns[k] = c
    return orig, counters


def restore(orig):
    for k, v in orig.items():
        ns[k] = v


def run_pass(apply, measure_points):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        run_metadata_pass("fake-token", apply=apply)
    return buf.getvalue()


def test_m_no_differences_no_writes():
    print("--- Test 1: -m with no differences ---")
    db_path = setup_db()
    seed_metadata(db_path, BASE_CATALOG)
    seed_versions(db_path)
    before = meta_snapshot(db_path)

    orig, counters = patch_data_paths()
    orig_fmp = ns["fetch_measure_points"]
    ns["fetch_measure_points"] = CallCounter(ret=list(BASE_CATALOG))
    try:
        out = run_pass(apply=False, measure_points=BASE_CATALOG)
    finally:
        ns["fetch_measure_points"] = orig_fmp
        restore(orig)

    after = meta_snapshot(db_path)
    check("reports no metadata changes", "No metadata changes" in out, f"got {out!r}")
    check("no -u prompt when no differences",
          "Run `python3 deye-logger.py -u` to apply the metadata update." not in out,
          f"got {out!r}")
    check("reports versions from telemetry_text", "MAIN: 9028-1727" in out and "HMI: 0000-C381" in out,
          f"got {out!r}")
    check("DB unchanged (no writes)", before == after)
    check("no latest fetch", len(counters["fetch_latest_data"].calls) == 0)
    check("no gap scan", len(counters["scan_and_fix_time_gaps"].calls) == 0)
    check("no history fetch", len(counters["fetch_historical_range"].calls) == 0)
    os.unlink(db_path)


def test_m_differences_prompt_no_writes():
    print("--- Test 2: -m with differences: prompt shown, DB unchanged ---")
    db_path = setup_db()
    # Seed metadata without the new alias so a difference exists.
    seed_metadata(db_path, [p for p in BASE_CATALOG if p != "TotalProductionGenerator"])
    seed_versions(db_path)
    before = meta_snapshot(db_path)

    orig, counters = patch_data_paths()
    orig_fmp = ns["fetch_measure_points"]
    catalog = list(BASE_CATALOG) + ["BrandNewUnknownPoint"]
    ns["fetch_measure_points"] = CallCounter(ret=catalog)
    try:
        out = run_pass(apply=False, measure_points=catalog)
    finally:
        ns["fetch_measure_points"] = orig_fmp
        restore(orig)

    after = meta_snapshot(db_path)
    check("reports differences", "Metadata changes" in out, f"got {out!r}")
    check("reports new/unknown column", "BrandNewUnknownPoint" in out, f"got {out!r}")
    check("reports versions", "MAIN: 9028-1727" in out, f"got {out!r}")
    check("shows -u prompt",
          "Run `python3 deye-logger.py -u` to apply the metadata update." in out,
          f"got {out!r}")
    check("DB unchanged (check only)", before == after)
    check("no latest fetch", len(counters["fetch_latest_data"].calls) == 0)
    check("no gap scan", len(counters["scan_and_fix_time_gaps"].calls) == 0)
    check("no history fetch", len(counters["fetch_historical_range"].calls) == 0)
    os.unlink(db_path)


def test_u_applies_update():
    print("--- Test 3: -u applies metadata update ---")
    db_path = setup_db()
    # Seed without TotalProductionGenerator so update has work to do.
    seed_metadata(db_path, [p for p in BASE_CATALOG if p != "TotalProductionGenerator"])
    seed_versions(db_path)

    orig, counters = patch_data_paths()
    orig_fmp = ns["fetch_measure_points"]
    catalog = list(BASE_CATALOG)  # includes TotalProductionGenerator
    ns["fetch_measure_points"] = CallCounter(ret=catalog)
    try:
        out = run_pass(apply=True, measure_points=catalog)
    finally:
        ns["fetch_measure_points"] = orig_fmp
        restore(orig)

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT api_field_code FROM column_metadata WHERE column_name=?",
        ("total_generator_production",)).fetchone()
    conn.close()
    check("column_metadata updated to preferred alias", row and row[0] == "TotalProductionGenerator",
          f"got {row}")
    check("reports update applied", "column_metadata updated" in out, f"got {out!r}")
    check("reports versions", "MAIN: 9028-1727" in out, f"got {out!r}")
    check("no -u prompt on update", "Run `python3 deye-logger.py -u`" not in out, f"got {out!r}")
    check("no latest fetch", len(counters["fetch_latest_data"].calls) == 0)
    check("no gap scan", len(counters["scan_and_fix_time_gaps"].calls) == 0)
    check("no history fetch", len(counters["fetch_historical_range"].calls) == 0)
    os.unlink(db_path)


def test_versions_fallback_no_data():
    print("--- Test 4: version report fallback when no data captured ---")
    db_path = setup_db()
    seed_metadata(db_path, BASE_CATALOG)

    orig_fmp = ns["fetch_measure_points"]
    ns["fetch_measure_points"] = CallCounter(ret=list(BASE_CATALOG))
    try:
        out = run_pass(apply=False, measure_points=BASE_CATALOG)
    finally:
        ns["fetch_measure_points"] = orig_fmp

    check("reports no-data fallback", "no data captured yet" in out, f"got {out!r}")
    os.unlink(db_path)


def test_compare_no_differences():
    print("--- Test 5: compare_column_metadata returns empty when in sync ---")
    db_path = setup_db()
    seed_metadata(db_path, BASE_CATALOG)
    diffs = compare_column_metadata(list(BASE_CATALOG))
    check("no diffs when metadata matches catalog", diffs == [], f"got {diffs}")
    os.unlink(db_path)


def test_compare_removed_from_catalog():
    print("--- Test 6: compare_column_metadata reports entry no longer in catalog ---")
    db_path = setup_db()
    seed_metadata(db_path, BASE_CATALOG)
    # Remove all aliases for a known column from the catalog.
    catalog = [p for p in BASE_CATALOG if p != "TotalProductionGenerator"]
    # Also remove the old alias if present
    catalog = [p for p in catalog if p != "TotalGeneratorProduction"]
    diffs = compare_column_metadata(catalog)
    check("reports no longer in catalog",
          any("no longer in catalog" in d and "total_generator_production" in d for d in diffs),
          f"got {diffs}")
    os.unlink(db_path)


def main():
    print("=" * 48)
    print("Deye Cloud — Metadata-only -m/-u Tests (#106)")
    print("=" * 48)
    test_m_no_differences_no_writes()
    test_m_differences_prompt_no_writes()
    test_u_applies_update()
    test_versions_fallback_no_data()
    test_compare_no_differences()
    test_compare_removed_from_catalog()
    print()
    print("=" * 48)
    print(f"Results: {PASSED} passed, {FAILED} failed")
    print("=" * 48)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
