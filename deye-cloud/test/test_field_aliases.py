#!/usr/bin/env python3
# Copyright 2026 C Lombard
# SPDX-License-Identifier: Apache-2.0

"""Measure-point rename / alias tests for deye-logger.py (design §12.5, #105).

Self-contained: sets dummy credentials, uses a temporary database, and never
touches the network, the real .env, or the production database. Verifies the
handling of Deye's 2026-10-25 rename TotalGeneratorProduction ->
TotalProductionGenerator (§5.8): history and realtime parsing via aliases,
the column_metadata alias rule (§9.3), completeness when the field is
captured under the new name, metadata-driven request-batch construction
(§4.2), the 2104007 invalid-point hint (§5.9), and the unmapped-catalog
report (§9.3).

Run with:
    python3 deye-cloud/test/test_field_aliases.py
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
build_history_batches = ns["build_history_batches"]
_report_history_batch_error = ns["_report_history_batch_error"]
parse_device_data = ns["parse_device_data"]
parse_history_response = ns["parse_history_response"]
save_records = ns["save_records"]
init_database = ns["init_database"]
populate_column_metadata = ns["populate_column_metadata"]

OLD_NAME = "TotalGeneratorProduction"
NEW_NAME = "TotalProductionGenerator"
COLUMN = "total_generator_production"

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


def history_ts():
    return str(int(datetime(2026, 11, 25, 0, 0, 46).timestamp()))


def make_history_record(api_key, value="4.60"):
    return parse_history_response(
        [{"time": history_ts(), "itemList": [{"key": api_key, "value": value}]}])[0]


def test_history_alias_mapping():
    print("--- Test 1: parse_history_response() alias mapping ---")
    rec_new = make_history_record(NEW_NAME, "4.60")
    check("new name maps to column", rec_new[COLUMN] == 4.6,
          f"got {rec_new[COLUMN]}")

    rec_old = make_history_record(OLD_NAME, "3.9")
    check("old name still maps to column", rec_old[COLUMN] == 3.9,
          f"got {rec_old[COLUMN]}")

    rec_none = make_history_record("SOC", "99")
    check("unrelated key leaves column None", rec_none[COLUMN] is None,
          f"got {rec_none[COLUMN]}")


def test_realtime_alias_chain():
    print("--- Test 2: parse_device_data() alias chain ---")
    device = {"deviceSn": "TEST123", "collectionTime": 1795557646, "dataList": [
        {"key": OLD_NAME, "value": "3.9"},
        {"key": NEW_NAME, "value": "4.60"},
    ]}
    rec = parse_device_data(device)
    check("old name wins when both are returned", rec[COLUMN] == 3.9,
          f"got {rec[COLUMN]}")

    device_new_only = {"deviceSn": "TEST123", "collectionTime": 1795557646,
                       "dataList": [{"key": NEW_NAME, "value": "4.60"}]}
    rec = parse_device_data(device_new_only)
    check("new name used when only it is returned", rec[COLUMN] == 4.6,
          f"got {rec[COLUMN]}")

    device_old_only = {"deviceSn": "TEST123", "collectionTime": 1795557646,
                       "dataList": [{"key": OLD_NAME, "value": "3.9"}]}
    rec = parse_device_data(device_old_only)
    check("old name used when only it is returned", rec[COLUMN] == 3.9,
          f"got {rec[COLUMN]}")


def metadata_api_field_code(measure_points):
    """Runs populate_column_metadata() against a fresh temp DB and returns the
    stored api_field_code for total_generator_production."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db_path = tmp.name
    ns["DB_NAME"] = db_path
    init_database()
    populate_column_metadata("fake-token", measure_points)
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT api_field_code FROM column_metadata WHERE column_name=?",
        (COLUMN,)).fetchone()
    conn.close()
    os.unlink(db_path)
    return row[0] if row else None


def test_metadata_alias_selection():
    print("--- Test 3: populate_column_metadata() alias selection ---")
    base = ["SOC", "BatteryVoltage"]

    code = metadata_api_field_code(base + [NEW_NAME])
    check("new name stored when API returns it", code == NEW_NAME, f"got {code}")

    code = metadata_api_field_code(base + [OLD_NAME])
    check("old name stored when only it is returned", code == OLD_NAME, f"got {code}")

    code = metadata_api_field_code(base + [OLD_NAME, NEW_NAME])
    check("latest alias wins when both are returned", code == NEW_NAME, f"got {code}")

    code = metadata_api_field_code(base)
    check("original name kept when none are returned", code == OLD_NAME, f"got {code}")


def test_completeness_via_alias():
    print("--- Test 4: save_records() completeness via new name ---")
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db_path = tmp.name
    ns["DB_NAME"] = db_path
    init_database()

    # 45-field history record where the generator field arrives under the
    # renamed measure point.
    col_to_api = {v: k for k, v in HISTORY_FIELD_MAP.items() if v != COLUMN}
    col_to_api[COLUMN] = NEW_NAME  # capture via the new name
    items = [{"key": col_to_api[c], "value": "1.5"} for c in EXPECTED_FIELDS]
    rec = parse_history_response([{"time": history_ts(), "itemList": items}])[0]

    n = save_records([rec])
    check("record inserted", n == 1, f"got {n}")

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("SELECT complete, total_generator_production FROM inverter_telemetry")
    complete, tgp = cur.fetchone()
    conn.close()
    os.unlink(db_path)

    check("stored via renamed measure point", tgp == 1.5, f"got {tgp}")
    check("record complete='Y' (45/45 fields)", complete == "Y", f"got {complete}")


def test_history_batch_construction():
    print("--- Test 5: build_history_batches() name resolution ---")
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db_path = tmp.name
    ns["DB_NAME"] = db_path
    init_database()  # no column_metadata rows yet

    batches = build_history_batches()
    flat = [p for b in batches for p in b]
    check("9 batches of 5 columns resolved", len(batches) == 9
          and all(len(b) == 5 for b in batches))
    check("generator column requested under newest alias",
          NEW_NAME in flat and OLD_NAME not in flat, f"got {flat}")
    check("no measure point requested twice", len(flat) == len(set(flat)))

    # A stored column_metadata.api_field_code must win over the fallback.
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT OR REPLACE INTO column_metadata "
                 "(column_name, api_field_code) VALUES (?, ?)",
                 (COLUMN, "TotalSomethingElse"))
    conn.commit()
    conn.close()

    flat = [p for b in build_history_batches() for p in b]
    check("stored api_field_code wins over alias fallback",
          "TotalSomethingElse" in flat and NEW_NAME not in flat, f"got {flat}")
    os.unlink(db_path)


def test_invalid_measure_point_hint():
    print("--- Test 6: one-shot actionable hint for code 2104007 ---")
    import contextlib
    import io
    ns["_REPORTED_BATCH_ERRORS"].clear()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _report_history_batch_error(["RenamedPoint"],
                                    {"code": "2104007", "msg": "measure point invalid"})
        _report_history_batch_error(["RenamedPoint"],  # repeat: deduped
                                    {"code": "2104007", "msg": "measure point invalid"})
        _report_history_batch_error(["OtherPoint"],
                                    {"code": "9999999", "msg": "boom"})
    out = buf.getvalue()
    ns["_REPORTED_BATCH_ERRORS"].clear()

    check("2104007 prints the actionable hint",
          "measure point invalid" in out and "-m" in out and "-ci" in out,
          f"got {out!r}")
    check("repeat rejection reported once only",
          out.count("measure point invalid") == 1, f"got {out!r}")
    check("other codes keep the generic error",
          "boom" in out and "API error for batch" in out, f"got {out!r}")


def test_unmapped_catalog_report():
    print("--- Test 7: unmapped catalog entries reported by -m ---")
    import contextlib
    import io
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db_path = tmp.name
    ns["DB_NAME"] = db_path
    init_database()

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        populate_column_metadata("fake-token",
                                 ["SOC", "BatteryVoltage", "BrandNewPoint"])
    out = buf.getvalue()
    os.unlink(db_path)

    line = next((l for l in out.splitlines() if "not mapped to any column" in l), "")
    check("unmapped entry is reported", "BrandNewPoint" in line, f"got {line!r}")
    check("known entries are not reported as unmapped",
          "SOC" not in line and "BatteryVoltage" not in line, f"got {line!r}")


def main():
    print("=" * 48)
    print("Deye Cloud — Measure-Point Rename / Alias Tests")
    print("=" * 48)
    test_history_alias_mapping()
    test_realtime_alias_chain()
    test_metadata_alias_selection()
    test_completeness_via_alias()
    test_history_batch_construction()
    test_invalid_measure_point_hint()
    test_unmapped_catalog_report()
    print()
    print("=" * 48)
    print(f"Results: {PASSED} passed, {FAILED} failed")
    print("=" * 48)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
