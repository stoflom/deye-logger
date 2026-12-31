#!/usr/bin/env python3
# Copyright 2026 C Lombard
# SPDX-License-Identifier: Apache-2.0


import sys
import os
import argparse
import time
import signal
import sqlite3
import re
import json
import requests
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

# ==================== CONFIGURATION ====================
SCRIPT_VERSION = "3.4.0"
# Major.minor must agree with deye-cloud-design.md (design v3.4)
# Fallback default: database in the same directory as the script
# SCRIPT_DIR can be overridden via DEYE_SCRIPT_DIR env var (useful for testing)
SCRIPT_DIR = os.environ.get("DEYE_SCRIPT_DIR", os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB_NAME = os.path.join(SCRIPT_DIR, "deye_solar_data.db")
APP_ID = os.getenv("DEYE_APP_ID")
APP_SECRET = os.getenv("DEYE_APP_SECRET")
DEYE_EMAIL = os.getenv("DEYE_EMAIL")
DEYE_PASSWORD = os.getenv("DEYE_PASSWORD")
INVERTER_SN = os.getenv("DEYE_INVERTER_SN")
BASE_URL = os.getenv("DEYE_BASE_URL", "https://eu1-developer.deyecloud.com")
GAP_THRESHOLD_MINUTES = 3
# =======================================================

# ── Lock File Management ──────────────────────────────────
LOCK_FILE_NAME = "deye_refresh.lock"
_lock_file_path = None
_lock_file_fd = None

def _get_lock_file_path():
    """Resolve lock file path relative to the script directory."""
    return os.path.join(SCRIPT_DIR, LOCK_FILE_NAME)

def _acquire_lock():
    """Acquire the lock file. Returns True on success, False if lock is held by a live process."""
    global _lock_file_path, _lock_file_fd
    _lock_file_path = _get_lock_file_path()

    if os.path.exists(_lock_file_path):
        try:
            with open(_lock_file_path, 'r') as f:
                info = json.load(f)
            pid = info.get("pid", -1)
            started_at = info.get("started_at", "unknown")
            # Check if the PID is still alive
            try:
                os.kill(pid, 0)
                print(f"ERROR: Refresh already in progress (PID {pid}, started {started_at}). Use --force to override.")
                return False
            except ProcessLookupError:
                print(f"WARNING: Stale lock file found (PID {pid} no longer running). Clearing...")
                os.remove(_lock_file_path)
            except PermissionError:
                # Process exists but we don't have permission — treat as active
                print(f"ERROR: Refresh already in progress (PID {pid}, started {started_at}). Use --force to override.")
                return False
        except (json.JSONDecodeError, IOError):
            # Corrupt lock file — remove and proceed
            print("WARNING: Corrupt lock file found. Clearing...")
            try:
                os.remove(_lock_file_path)
            except IOError:
                pass

    # Write our own lock file
    lock_info = {
        "pid": os.getpid(),
        "started_at": datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
    }
    _lock_file_fd = open(_lock_file_path, 'w')
    json.dump(lock_info, _lock_file_fd)
    _lock_file_fd.flush()
    return True

def _release_lock():
    """Release the lock file."""
    global _lock_file_path, _lock_file_fd
    try:
        if _lock_file_fd:
            _lock_file_fd.close()
            _lock_file_fd = None
    except IOError:
        pass
    if _lock_file_path and os.path.exists(_lock_file_path):
        try:
            os.remove(_lock_file_path)
        except IOError:
            pass
        _lock_file_path = None

def _force_lock():
    """Force-remove the lock file regardless of process state."""
    global _lock_file_path
    _lock_file_path = _get_lock_file_path()
    if os.path.exists(_lock_file_path):
        try:
            with open(_lock_file_path, 'r') as f:
                info = json.load(f)
            pid = info.get("pid", -1)
            print(f"WARNING: Force mode — stale lock cleared (PID {pid}).")
            os.remove(_lock_file_path)
        except (json.JSONDecodeError, IOError):
            print("WARNING: Force mode — corrupt lock cleared.")
            try:
                os.remove(_lock_file_path)
            except IOError:
                pass
    _lock_file_path = None

def _lock_cleanup(signum=None, frame=None):
    """Signal handler to ensure lock file is always cleaned up."""
    _release_lock()
    if signum is not None:
        sys.exit(0)

# =======================================================

if not APP_ID or not APP_SECRET or not DEYE_EMAIL or not DEYE_PASSWORD or not INVERTER_SN:
    print("Error: Missing required credentials. Copy .env.example to .env and fill in your values.")
    exit(1)

# Field mapping: DB column -> DeyeAPI key names (try in order, for realtime API)
FIELD_MAP = {
    "daily_energy": ["DailyActiveProduction"],
    "total_energy": ["TotalActiveProduction"],
    "current_power": ["InverterOutputPowerL1L2", "TotalGridPower"],
    "battery_soc": ["SOC", "BatterySoc"],
    "battery_voltage": ["BatteryVoltage"],
    "battery_current": ["BatteryCurrent"],
    "grid_power": ["TotalGridPower"],
    "grid_voltage": ["GridVoltageL1L2"],
    "grid_frequency": ["GridFrequency"],
    "pv1_voltage": ["DCVoltagePV1"],
    "pv1_current": ["DCCurrentPV1"],
    "pv1_power": ["DCPowerPV1"],
    "pv2_voltage": ["DCVoltagePV2"],
    "pv2_current": ["DCCurrentPV2"],
    "pv2_power": ["DCPowerPV2"],
    "load_power": ["UPSLoadPower"],
    "pv3_voltage": ["DCVoltagePV3"],
    "pv3_current": ["DCCurrentPV3"],
    "pv3_power": ["DCPowerPV3"],
    "total_dc_power": ["TotalDCInputPower"],
    "total_consumption_power": ["TotalConsumptionPower"],
    "cumulative_consumption": ["CumulativeConsumption"],
    "daily_consumption": ["DailyConsumption"],
    "battery_power": ["BatteryPower"],
    "total_charge_energy": ["TotalChargeEnergy"],
    "total_discharge_energy": ["TotalDischargeEnergy"],
    "daily_charging_energy": ["DailyChargingEnergy"],
    "daily_discharging_energy": ["DailyDischargingEnergy"],
    "cumulative_grid_feed_in": ["CumulativeGridFeedIn"],
    "cumulative_energy_purchased": ["CumulativeEnergyPurchased"],
    "daily_grid_feed_in": ["DailyGridFeedIn"],
    "daily_energy_purchased": ["DailyEnergyPurchased"],
    "load_voltage": ["LoadVoltageL1L2"],
    "grid_current": ["GridCurrentL1L2"],
    "external_ct_power": ["ExternalCTPowerL1L2"],
    "battery_rated_capacity": ["BatteryRatedCapacity"],
    "battery_temp": ["Temperature- Battery"],
    "dc_temp": ["DC Temperature"],
    "ac_temp": ["AC Temperature"],
    "generator_frequency": ["GeneratorFrequency"],
    "generator_voltage": ["GenVoltage"],
    # Deye renamed this measure point in 2026-10-25 (old name first, #105)
    "total_generator_production": ["TotalGeneratorProduction", "TotalProductionGenerator"],
    "ac_voltage": ["ACVoltageRUA"],
    "ac_current": ["ACCurrentRUA"],
    "rated_power": ["RatedPower"],
}

# All fields the script expects in a complete record
EXPECTED_FIELDS = [
    "daily_energy", "total_energy", "current_power", "battery_soc",
    "battery_voltage", "battery_current", "grid_power", "grid_voltage", "grid_frequency",
    "pv1_voltage", "pv1_current", "pv1_power", "pv2_voltage", "pv2_current", "pv2_power",
    "load_power", "pv3_voltage", "pv3_current", "pv3_power", "total_dc_power",
    "total_consumption_power", "cumulative_consumption", "daily_consumption",
    "battery_power", "total_charge_energy", "total_discharge_energy",
    "daily_charging_energy", "daily_discharging_energy",
    "cumulative_grid_feed_in", "cumulative_energy_purchased",
    "daily_grid_feed_in", "daily_energy_purchased",
    "load_voltage", "grid_current", "external_ct_power",
    "battery_rated_capacity", "battery_temp", "dc_temp", "ac_temp",
    "generator_frequency", "generator_voltage", "total_generator_production",
    "ac_voltage", "ac_current", "rated_power",
]

# Fields that are unlikely to be zero when the inverter is producing or consuming power.
# If these are all missing or zero, the API response is likely spurious.
KEY_FIELDS = ["total_energy", "daily_energy", "grid_power", "total_dc_power", "total_consumption_power"]

# History request batches, defined as groups of DB columns (API limit: max 5
# measure points per call). The API name actually requested for each column is
# resolved at fetch time by build_history_batches() — the alias stored in
# column_metadata (the one the API currently returns, refreshed by -m/-u),
# falling back to the newest alias in HISTORY_FIELD_MAP for the column
# (design §4.2, #105).
HISTORY_COLUMN_BATCHES = [
    ["daily_energy", "total_energy", "current_power", "battery_soc", "battery_voltage"],
    ["battery_current", "grid_power", "grid_voltage", "grid_frequency", "pv2_power"],
    ["pv1_voltage", "pv1_current", "pv1_power", "pv2_voltage", "pv2_current"],
    ["load_power", "pv3_voltage", "pv3_current", "pv3_power", "total_dc_power"],
    ["total_consumption_power", "cumulative_consumption", "daily_consumption",
     "battery_power", "total_charge_energy"],
    ["total_discharge_energy", "daily_charging_energy", "daily_discharging_energy",
     "cumulative_grid_feed_in", "cumulative_energy_purchased"],
    ["daily_grid_feed_in", "daily_energy_purchased", "load_voltage",
     "grid_current", "external_ct_power"],
    ["battery_rated_capacity", "battery_temp", "dc_temp", "ac_temp", "rated_power"],
    ["generator_frequency", "generator_voltage", "total_generator_production",
     "ac_voltage", "ac_current"],
]

# History API measure point name -> DB column mapping
HISTORY_FIELD_MAP = {
    "DailyActiveProduction": "daily_energy",
    "TotalActiveProduction": "total_energy",
    "InverterOutputPowerL1L2": "current_power",
    "SOC": "battery_soc",
    "BatteryVoltage": "battery_voltage",
    "BatteryCurrent": "battery_current",
    "TotalGridPower": "grid_power",
    "GridVoltageL1L2": "grid_voltage",
    "GridFrequency": "grid_frequency",
    "DCVoltagePV1": "pv1_voltage",
    "DCCurrentPV1": "pv1_current",
    "DCPowerPV1": "pv1_power",
    "DCVoltagePV2": "pv2_voltage",
    "DCCurrentPV2": "pv2_current",
    "DCPowerPV2": "pv2_power",
    "UPSLoadPower": "load_power",
    "DCVoltagePV3": "pv3_voltage",
    "DCCurrentPV3": "pv3_current",
    "DCPowerPV3": "pv3_power",
    "TotalDCInputPower": "total_dc_power",
    "TotalConsumptionPower": "total_consumption_power",
    "CumulativeConsumption": "cumulative_consumption",
    "DailyConsumption": "daily_consumption",
    "BatteryPower": "battery_power",
    "TotalChargeEnergy": "total_charge_energy",
    "TotalDischargeEnergy": "total_discharge_energy",
    "DailyChargingEnergy": "daily_charging_energy",
    "DailyDischargingEnergy": "daily_discharging_energy",
    "CumulativeGridFeedIn": "cumulative_grid_feed_in",
    "CumulativeEnergyPurchased": "cumulative_energy_purchased",
    "DailyGridFeedIn": "daily_grid_feed_in",
    "DailyEnergyPurchased": "daily_energy_purchased",
    "LoadVoltageL1L2": "load_voltage",
    "GridCurrentL1L2": "grid_current",
    "ExternalCTPowerL1L2": "external_ct_power",
    "BatteryRatedCapacity": "battery_rated_capacity",
    "Temperature- Battery": "battery_temp",
    "DC Temperature": "dc_temp",
    "AC Temperature": "ac_temp",
    "GeneratorFrequency": "generator_frequency",
    "GenVoltage": "generator_voltage",
    "TotalGeneratorProduction": "total_generator_production",
    "TotalProductionGenerator": "total_generator_production",  # rename 2026-10-25 (#105)
    "ACVoltageRUA": "ac_voltage",
    "ACCurrentRUA": "ac_current",
    "RatedPower": "rated_power",
}


def _latest_alias(db_column):
    """Newest alias for db_column in HISTORY_FIELD_MAP.

    Map insertion order is oldest -> newest naming, so the last key mapping
    to the column is the name the API most likely returns today.
    """
    names = [k for k, v in HISTORY_FIELD_MAP.items() if v == db_column]
    return names[-1] if names else None


def build_history_batches():
    """Builds the API measure-point name batches for history requests.

    Per column, the stored column_metadata.api_field_code is used when
    available (set by -m/-u, design §9.3 — the alias the API currently
    returns), falling back to _latest_alias(). After a Deye rename (§5.8)
    the request therefore follows the alias map + one -m run; the batching
    itself never needs editing (§4.2).
    """
    name_by_column = {}
    conn = sqlite3.connect(DB_NAME)
    try:
        cursor = conn.execute(
            "SELECT column_name, api_field_code FROM column_metadata "
            "WHERE api_field_code IS NOT NULL")
        for col, code in cursor:
            name_by_column[col] = code
    except sqlite3.Error as e:
        print(f"  ERROR [build_history_batches -> column_metadata]: {type(e).__name__}: {e}")
    finally:
        conn.close()

    batches = []
    for cols in HISTORY_COLUMN_BATCHES:
        batch = []
        for col in cols:
            name = name_by_column.get(col) or _latest_alias(col)
            if name and name not in batch:
                batch.append(name)
        batches.append(batch)
    return batches


def _derive_unit(api_field_code: str, db_column: str) -> str:
    """Derives unit from API field code or DB column name as fallback.

    Splits the field code into word segments (by camelCase boundaries and
    acronyms) for accurate matching. Uses DB column as fallback.
    """
    # Split API field code into word segments using regex
    # e.g. 'DailyActiveProduction' -> ['Daily', 'Active', 'Production']
    #      'DCVoltagePV1' -> ['DC', 'Voltage', 'PV1']
    #      'InverterOutputPowerL1L2' -> ['Inverter', 'Output', 'Power', 'L1L2']
    # Matches: acronyms (consecutive uppercase) followed by lowercase words
    words = re.findall(r'[A-Z]+(?=[A-Z][a-z]|[\d\W]|$)|[A-Z]?[a-z]+|[0-9]+', api_field_code)

    upper_words = [w.upper() for w in words]
    # Check ALL words for the most specific matches first
    for w in upper_words:
        if w == "POWER" or w == "WATT":
            return "W"
    for w in upper_words:
        if w == "CURRENT" or w == "CT":
            return "A"
    for w in upper_words:
        if w == "FREQUENCY":
            return "Hz"
        if "TEMPERATURE" in w or w == "TEMP":
            return "°C"

    # Then check for voltage-related words
    for w in upper_words:
        if w == "VOLTAGE" or w in ("AC", "DC", "PV"):
            return "V"

    # Then check energy-related words
    for w in upper_words:
        if w in ("ENERGY", "PRODUCTION", "CONSUMPTION", "CHARGE",
                 "DISCHARGE", "FEED", "PURCHASED"):
            return "kWh"
        if "SOC" in w:
            return "%"

    for w in upper_words:
        if "RATED" in w and "CAPACITY" in w:
            return "Ah"
        if "RATED" in w and "POWER" in w:
            return "W"

    # Fallback to DB column name
    lower = db_column.lower()
    if "voltage" in lower:
        return "V"
    if "current" in lower:
        return "A"
    if "power" in lower:
        return "W"
    if any(k in lower for k in ["energy", "production", "consumption"]):
        return "kWh"
    if "soc" in lower:
        return "%"
    if "frequency" in lower:
        return "Hz"
    if "temp" in lower:
        return "°C"
    if "capacity" in lower:
        return "Ah"

    return ""


def _field_code_to_label(field_code: str) -> str:
    """Converts a DeyeCloud API field code to a human-readable label.

    Handles common patterns:
    - camelCase: 'DailyActiveProduction' → 'Daily Active Production'
    - acronyms followed by words: 'DCVoltagePV1' → 'DC Voltage PV1'
    - special cases: 'Temperature- Battery' → 'Battery Temperature'
    """
    # Special case with hyphen
    if "-" in field_code:
        parts = field_code.split("-", 1)
        return parts[1].strip() + " " + parts[0].strip() if len(parts[1].strip()) < len(parts[0].strip()) else parts[0].strip() + " " + parts[1].strip()

    # Insert spaces before:
    # 1. An uppercase char preceded by lowercase (DailyActive → Daily Active)
    # 2. An uppercase char followed by lowercase and preceded by uppercase (DCVoltage → DC Voltage)
    result = []
    for i, ch in enumerate(field_code):
        if i > 0:
            prev_ch = field_code[i - 1]
            if ch.isupper():
                if prev_ch.islower():
                    result.append(" ")
                elif prev_ch.isupper() and i + 1 < len(field_code) and field_code[i + 1].islower():
                    result.append(" ")
        result.append(ch)
    return "".join(result)


def fetch_measure_points(token: str) -> list:
    """Fetches measure point field codes from DeyeCloud API.

    The API returns a flat list of field name strings (e.g. ['SOC', 'BatteryVoltage', ...]).
    No per-field metadata (label, unit, description) is returned.

    Returns the list of field name strings, or empty list on failure.
    """
    url = f"{BASE_URL}/v1.0/device/measurePoints"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {"deviceSn": INVERTER_SN}
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()
        if data.get("code") == "1000000":
            measure_points = data.get("measurePoints", [])
            # API may return a flat list of strings (actual format)
            if measure_points and isinstance(measure_points[0], str):
                return measure_points
            # Fallback: nested list of objects with 'name' field
            if isinstance(measure_points, list):
                return [mp.get("name", mp.get("fieldCode", mp.get("code", ""))) for mp in measure_points if isinstance(mp, dict)]
            return []
        else:
            print(f"  \u26a0\ufe0f Measure points API error: {data.get('msg', 'Unknown error')}")
            return []
    except Exception as e:
        print(f"  \u26a0\ufe0f Measure points fetch error: {e}")
        return []


def populate_column_metadata(token: str, measure_points: list = None, report_unmapped: bool = True) -> bool:
    """Fetches column metadata from DeyeCloud API and stores in column_metadata table.

    Known columns are upserted (INSERT OR REPLACE) so that previously-known
    columns are preserved even if the API returns fewer fields. The API returns
    a flat list of field name strings; labels and units are derived from the
    field codes using _field_code_to_label() and _derive_unit().

    `measure_points` may be supplied by the caller to avoid a duplicate API call
    (used by the -u/--update metadata pass, design §7.2/§9.3). Returns True if
    metadata was updated, False if the API failed (existing data preserved).
    """
    print("  Fetching column metadata from DeyeCloud API...")

    # Build map: API field code -> DB column name
    api_to_db = {k: v for k, v in HISTORY_FIELD_MAP.items()}

    # Fetch measure points from API (flat list of field name strings),
    # reusing a caller-supplied list to avoid a duplicate API call.
    if measure_points is None:
        measure_points = fetch_measure_points(token)
    if not measure_points:
        print("  \u26a0\ufe0f Could not fetch measure points from API. Keeping existing column metadata.")
        return False

    # Convert flat list to a set for fast lookup
    available_api_fields = set(measure_points)

    # Report catalog entries that map to no known column (design §9.3, 3.3) —
    # makes a Deye rename discoverable (a freshly renamed point lands here).
    unmapped = sorted(available_api_fields - set(HISTORY_FIELD_MAP))
    if unmapped and report_unmapped:
        print(f"  \u2139\ufe0f  {len(unmapped)} catalog entrie(s) not mapped to any column: "
              f"{', '.join(unmapped)}")

    # Alias handling (#105, design §5.8/§9.3): when several API codes map to
    # the same column (a Deye rename), only the code the API currently returns
    # is stored in column_metadata — the latest alias in map order wins when
    # several are returned — and if none of the aliases are returned, the
    # first one in map order (the original name) is kept.
    codes_by_column = {}
    for api_code, db_col in HISTORY_FIELD_MAP.items():
        codes_by_column.setdefault(db_col, []).append(api_code)
    skip_codes = set()
    for codes in codes_by_column.values():
        if len(codes) > 1:
            preferred = next((c for c in reversed(codes) if c in available_api_fields), codes[0])
            skip_codes.update(c for c in codes if c != preferred)

    # Define sort order for DB columns (matches the DB schema column order)
    column_order = [
        "device_timestamp", "fetch_timestamp", "inverter_sn",  # metadata first
        "complete",  # status flag
        "daily_energy", "total_energy", "current_power", "battery_soc",
        "battery_voltage", "battery_current", "grid_power", "grid_voltage", "grid_frequency",
        "pv1_voltage", "pv1_current", "pv1_power", "pv2_voltage", "pv2_current", "pv2_power",
        "load_power", "pv3_voltage", "pv3_current", "pv3_power", "total_dc_power",
        "total_consumption_power", "cumulative_consumption", "daily_consumption",
        "battery_power", "total_charge_energy", "total_discharge_energy",
        "daily_charging_energy", "daily_discharging_energy",
        "cumulative_grid_feed_in", "cumulative_energy_purchased",
        "daily_grid_feed_in", "daily_energy_purchased",
        "load_voltage", "grid_current", "external_ct_power",
        "battery_rated_capacity", "battery_temp", "dc_temp", "ac_temp",
        "generator_frequency", "generator_voltage", "total_generator_production",
        "ac_voltage", "ac_current", "rated_power"
    ]

    # Get DB connection
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    # Track stats
    found_from_api = 0
    missing_from_api = 0

    # Process each known column from HISTORY_FIELD_MAP
    for api_field_code, db_column in sorted(api_to_db.items(),
                                            key=lambda x: column_order.index(x[1]) if x[1] in column_order else 999):
        if api_field_code in skip_codes:
            continue  # alias of a column stored under its preferred code
        # Derive display label from field code
        display_label = _field_code_to_label(api_field_code)

        # Derive unit
        unit = _derive_unit(api_field_code, db_column)

        # Description from API if available (not supported in this API format)
        description = ""

        # All telemetry columns are numeric
        is_numeric = 1

        # Sort order based on position in column_order
        sort_order = column_order.index(db_column) if db_column in column_order else len(column_order)

        # Check if this field is available from the API
        if api_field_code in available_api_fields:
            found_from_api += 1
        else:
            missing_from_api += 1

        cursor.execute('''
            INSERT OR REPLACE INTO column_metadata
            (column_name, display_label, is_numeric, unit, api_field_code, description, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (db_column, display_label, is_numeric, unit, api_field_code, description, sort_order))

    # Add metadata columns (not from API measurePoints)
    metadata_columns = [
        ("device_timestamp", "Timestamp", 0, "", None, 0),
        ("fetch_timestamp", "Fetch Time", 0, "", None, 1),
        ("inverter_sn", "Inverter SN", 0, "", None, 2),
    ]
    for col_name, label, is_num, unit, api_code, sort_ord in metadata_columns:
        cursor.execute('''
            INSERT OR REPLACE INTO column_metadata
            (column_name, display_label, is_numeric, unit, api_field_code, description, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (col_name, label, is_num, unit, api_code, "", sort_ord))

    conn.commit()

    # Report
    cursor.execute("SELECT COUNT(*) FROM column_metadata")
    count = cursor.fetchone()[0]
    print(f"  \u2705 Stored {count} column metadata records.")
    print(f"     {found_from_api} fields available from DeyeCloud API, {missing_from_api} not returned by API.")

    conn.close()
    return True


def init_database():
    """Sets up SQLite schema with explicit timestamp index for fast gap checking."""
    os.makedirs(os.path.dirname(DB_NAME), exist_ok=True)
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS inverter_telemetry (
            device_timestamp TEXT PRIMARY KEY,
            fetch_timestamp TEXT,
            inverter_sn TEXT,
            complete TEXT CHECK(complete IN ('Y', 'N')),
            daily_energy REAL,
            total_energy REAL,
            current_power REAL,
            battery_soc REAL,
            battery_voltage REAL,
            battery_current REAL,
            grid_power REAL,
            grid_voltage REAL,
            grid_frequency REAL,
            pv1_voltage REAL,
            pv1_current REAL,
            pv1_power REAL,
            pv2_voltage REAL,
            pv2_current REAL,
            pv2_power REAL,
            load_power REAL,
            pv3_voltage REAL,
            pv3_current REAL,
            pv3_power REAL,
            total_dc_power REAL,
            total_consumption_power REAL,
            cumulative_consumption REAL,
            daily_consumption REAL,
            battery_power REAL,
            total_charge_energy REAL,
            total_discharge_energy REAL,
            daily_charging_energy REAL,
            daily_discharging_energy REAL,
            cumulative_grid_feed_in REAL,
            cumulative_energy_purchased REAL,
            daily_grid_feed_in REAL,
            daily_energy_purchased REAL,
            load_voltage REAL,
            grid_current REAL,
            external_ct_power REAL,
            battery_rated_capacity REAL,
            battery_temp REAL,
            dc_temp REAL,
            ac_temp REAL,
            generator_frequency REAL,
            generator_voltage REAL,
            total_generator_production REAL,
            ac_voltage REAL,
            ac_current REAL,
            rated_power REAL
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_timestamp ON inverter_telemetry(device_timestamp)')
    try:
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_complete ON inverter_telemetry(complete)')
    except sqlite3.OperationalError:
        pass  # column may be added by migration below
    # Non-numeric API values only, one row per api_key, updated on value
    # change (design §6.4)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS telemetry_text (
            api_key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )
    ''')
    # Migration tracking table
    cursor.execute('CREATE TABLE IF NOT EXISTS _schema_migrations (key TEXT PRIMARY KEY, done INTEGER DEFAULT 1)')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS gap_attempts (
            gap_start TEXT,
            gap_end TEXT,
            attempted_at TEXT,
            records_imported INTEGER DEFAULT 0,
            PRIMARY KEY (gap_start, gap_end)
        )
    ''')
    # Table for tracking spurious records for later deletion
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS spurious_records (
            device_timestamp TEXT PRIMARY KEY,
            cumulative_consumption REAL,
            previous_cumulative_consumption REAL,
            identified_at TEXT
        )
    ''')
    # Column metadata table (populated by fetch_measure_points API on each run)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS column_metadata (
            column_name TEXT PRIMARY KEY,
            display_label TEXT,
            is_numeric INTEGER,
            unit TEXT,
            api_field_code TEXT,
            description TEXT,
            sort_order INTEGER
        )
    ''')
    # Migrate existing databases: add columns if missing
    for col in ["daily_energy", "total_energy", "pv1_voltage", "pv1_current", "pv1_power", "pv2_voltage", "pv2_current", "pv2_power", "load_power",
                "pv3_voltage", "pv3_current", "pv3_power", "total_dc_power",
                "total_consumption_power", "cumulative_consumption", "daily_consumption",
                "battery_power", "total_charge_energy", "total_discharge_energy",
                "daily_charging_energy", "daily_discharging_energy",
                "cumulative_grid_feed_in", "cumulative_energy_purchased",
                "daily_grid_feed_in", "daily_energy_purchased",
                "load_voltage", "grid_current", "external_ct_power",
                "battery_rated_capacity", "battery_temp", "dc_temp", "ac_temp",
                "generator_frequency", "generator_voltage", "total_generator_production",
                "ac_voltage", "ac_current", "rated_power", "complete"]:
        try:
            cursor.execute(f"ALTER TABLE inverter_telemetry ADD COLUMN {col} REAL")
        except sqlite3.OperationalError:
            pass  # column already exists

    # Convert complete column from REAL to TEXT if needed (existing databases may have it as REAL)
    try:
        cursor.execute("SELECT typeof(complete) FROM inverter_telemetry LIMIT 1")
        row = cursor.fetchone()
        col_type = row[0] if row else None
        if col_type in ("integer", "real"):
            print("  Converting complete column from REAL to TEXT...")
            # Create new table with TEXT complete column
            cursor.execute("SELECT sql FROM sqlite_master WHERE name='inverter_telemetry' AND type='table'")
            ddl = cursor.fetchone()[0]
            ddl = ddl.replace("complete REAL", "complete TEXT CHECK(complete IN ('Y', 'N'))")
            new_table = "inverter_telemetry_text"
            ddl = ddl.replace("inverter_telemetry", new_table)
            cursor.executescript(ddl)
            cursor.execute("INSERT OR REPLACE INTO " + new_table + " SELECT * FROM inverter_telemetry")
            cursor.execute("DROP TABLE inverter_telemetry")
            cursor.execute("ALTER TABLE " + new_table + " RENAME TO inverter_telemetry")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_timestamp ON inverter_telemetry(device_timestamp)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_complete ON inverter_telemetry(complete)")
            # Fix any NULL or non-Y/N values
            cursor.execute("UPDATE inverter_telemetry SET complete = 'Y' WHERE complete IS NULL OR complete NOT IN ('Y', 'N')")
            print("  ✅ complete column converted to TEXT.")
    except sqlite3.Error:
        pass  # column doesn't exist yet or other error, migration will handle it

    # Sort rows by device_timestamp if not already ordered (one-time migration)
    cursor.execute("SELECT 1 FROM _schema_migrations WHERE key = 'telemetry_sorted'")
    if cursor.fetchone() is None:
        cursor.execute("SELECT COUNT(*) FROM inverter_telemetry")
        count = cursor.fetchone()[0]
        if count > 0:
            cursor.execute("SELECT device_timestamp FROM inverter_telemetry WHERE rowid = (SELECT MIN(rowid) FROM inverter_telemetry)")
            first_row = cursor.fetchone()[0]
            cursor.execute("SELECT MIN(device_timestamp) FROM inverter_telemetry")
            min_ts = cursor.fetchone()[0]
            if first_row != min_ts:
                print("  Reordering telemetry table by measurement time...")
                cursor.execute("SELECT sql FROM sqlite_master WHERE name='inverter_telemetry' AND type='table'")
                ddl = cursor.fetchone()[0]
                new_ddl = ddl.replace("inverter_telemetry", "inverter_telemetry_sorted")
                cursor.executescript(new_ddl)
                cursor.execute("INSERT INTO inverter_telemetry_sorted SELECT * FROM inverter_telemetry ORDER BY device_timestamp")
                cursor.execute("DROP TABLE inverter_telemetry")
                cursor.execute("ALTER TABLE inverter_telemetry_sorted RENAME TO inverter_telemetry")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_timestamp ON inverter_telemetry(device_timestamp)")
                print(f"  ✅ Table reordered ({count} rows).")
            cursor.execute("INSERT OR IGNORE INTO _schema_migrations (key) VALUES ('telemetry_sorted')")

    # Clean gap_attempts — all historical gaps have been resolved (one-time migration)
    cursor.execute("SELECT 1 FROM _schema_migrations WHERE key = 'gap_attempts_cleared'")
    if cursor.fetchone() is None:
        cursor.execute("SELECT COUNT(*) FROM gap_attempts")
        gap_count = cursor.fetchone()[0]
        if gap_count > 0:
            cursor.execute("DELETE FROM gap_attempts")
            print(f"  🧹 Cleared {gap_count} stale gap attempt records.")
        cursor.execute("INSERT OR IGNORE INTO _schema_migrations (key) VALUES ('gap_attempts_cleared')")

    # Clean spurious_records — all spurious entries have been resolved (one-time migration)
    cursor.execute("SELECT 1 FROM _schema_migrations WHERE key = 'spurious_records_cleared'")
    if cursor.fetchone() is None:
        cursor.execute("SELECT COUNT(*) FROM spurious_records")
        spur_count = cursor.fetchone()[0]
        if spur_count > 0:
            cursor.execute("DELETE FROM spurious_records")
            print(f"  🧹 Cleared {spur_count} stale spurious record entries.")
        cursor.execute("INSERT OR IGNORE INTO _schema_migrations (key) VALUES ('spurious_records_cleared')")

    # Replace telemetry_raw with telemetry_text (one-time migration, #93)
    cursor.execute("SELECT 1 FROM _schema_migrations WHERE key = 'telemetry_text'")
    if cursor.fetchone() is None:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='telemetry_raw'")
        if cursor.fetchone() is not None:
            cursor.execute("SELECT COUNT(*) FROM telemetry_raw")
            raw_count = cursor.fetchone()[0]
            cursor.execute("DROP TABLE telemetry_raw")
            print(f"  🗑  Dropped legacy telemetry_raw table ({raw_count} rows; duplicated inverter_telemetry data).")
        cursor.execute("INSERT OR IGNORE INTO _schema_migrations (key) VALUES ('telemetry_text')")

    conn.commit()
    conn.close()

def gap_already_attempted(gap_start, gap_end):
    """Returns True if this exact gap was already attempted for backfill."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM gap_attempts WHERE gap_start = ? AND gap_end = ?", (gap_start, gap_end))
    exists = cursor.fetchone() is not None
    conn.close()
    return exists

def record_gap_attempt(gap_start, gap_end, records_imported):
    """Records a backfill attempt so the gap is not retried."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        INSERT OR REPLACE INTO gap_attempts (gap_start, gap_end, attempted_at, records_imported)
        VALUES (?, ?, ?, ?)
    ''', (gap_start, gap_end, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), records_imported))
    conn.commit()
    conn.close()

def get_access_token():
    """Authenticates with Deye OpenAPI using email + password."""
    url = f"{BASE_URL}/v1.0/account/token?appId={APP_ID}"

    try:
        response = requests.post(url, json={
            "appSecret": APP_SECRET,
            "email": DEYE_EMAIL,
            "password": DEYE_PASSWORD,
        }, timeout=10)
        response.raise_for_status()
        data = response.json()
        if data.get("code") == "1000000":
            return data.get("accessToken") or data.get("data", {}).get("accessToken")
    except Exception as e:
        print(f"ERROR [get_access_token /v1.0/account/token appId={APP_ID}]: {type(e).__name__}: {e}")
        return None

def _to_number(value):
    """Best-effort numeric conversion for a Deye Cloud field value.

    Returns a float when `value` is (or parses to) a number; returns None for
    empty/None or non-numeric values (e.g. firmware strings like '9028-1727').
    Never raises — the API returns an untrusted superset of fields that are not
    all numeric (see design §5.7 / §6.4).
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _is_numeric(value) -> bool:
    """True if `value` parses to a number (see _to_number)."""
    return _to_number(value) is not None


def parse_device_data(device):
    """Converts DeyeAPI key-value dataList into a flat dict for saving.

    Missing fields are marked as None (not 0.0) so that incomplete/spurious
    API responses can be detected and rejected by save_records().

    Every returned field is captured verbatim in record["raw"] (api_key -> raw
    string) so save_records() can persist the non-numeric fields into
    telemetry_text.
    Numeric conversion of the known telemetry columns is best-effort and never
    raises, even when the API returns non-numeric fields (e.g. MAIN/HMI).
    """
    raw_data = device.get("dataList", [])

    # Capture every field verbatim (lossless) plus a numeric view for mapping.
    raw = {}
    kv = {}
    for item in raw_data:
        key = item.get("key")
        if key is None:
            continue
        val = item.get("value")
        raw[key] = "" if val is None else str(val)
        kv[key] = _to_number(val)

    record = {
        "device_timestamp": datetime.fromtimestamp(device.get("collectionTime", 0)).strftime('%Y-%m-%d %H:%M:%S'),
        "inverter_sn": device.get("deviceSn", INVERTER_SN),
        "raw": raw,
    }

    for col, keys in FIELD_MAP.items():
        found = False
        for k in keys:
            if k in kv:
                record[col] = kv[k]
                found = True
                break
        if not found:
            record[col] = None  # API didn't return this field

    return record

def fetch_latest_data(token):
    """Fetches the latest telemetry from DeyeCloud."""
    url = f"{BASE_URL}/v1.0/device/latest"
    headers = {"Authorization": f"Bearer {token}"}
    try:
        response = requests.post(url, json={"deviceList": [INVERTER_SN]}, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()
        if data.get("code") == "1000000":
            devices = data.get("deviceDataList", [])
            for d in devices:
                if d.get("deviceSn") == INVERTER_SN:
                    return parse_device_data(d)
        return None
    except Exception as e:
        print(f"ERROR [fetch_latest_data /v1.0/device/latest device={INVERTER_SN}]: {type(e).__name__}: {e}")
        return None

# History batch errors already reported in this process (one-shot, §5.9)
_REPORTED_BATCH_ERRORS = set()


def _report_history_batch_error(batch, res_data):
    """Reports a rejected/failed history measure-point batch (design §5.9).

    A `2104007 'measure point invalid'` response means Deye renamed or
    removed one of the requested points; print a one-shot actionable hint
    instead of repeating the error for every day of the fetch. Other codes
    keep the generic per-batch error.
    """
    code = str(res_data.get("code"))
    msg = res_data.get("msg", "")
    key = (code, tuple(batch))
    if key in _REPORTED_BATCH_ERRORS:
        return
    _REPORTED_BATCH_ERRORS.add(key)
    if code == "2104007":
        print(f"  \u26a0\ufe0f  History API rejected measure point(s) {list(batch)}: "
              f"code {code} '{msg}' — Deye may have renamed a measure point. "
              f"Add the new name to HISTORY_FIELD_MAP, run -m to refresh the "
              f"column metadata, then re-run -ci to repair.")
    else:
        print(f"  API error for batch {list(batch)}: code {code} '{msg}'")


def fetch_historical_range(token, start_date, end_date):
    """Queries Deye's history endpoint for intraday data in a date range.

    Batches measure points across multiple calls (API limit: 5 per call).
    Both start_date and end_date are datetime.date objects.

    The Deye history API caps at ~1440 data points per call (1 day at 1-min granularity),
    so we iterate day-by-day to ensure complete coverage.
    """
    url = f"{BASE_URL}/v1.0/device/history"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    all_entries = {}  # timestamp -> merged entry dict
    batches = build_history_batches()

    current = start_date
    while current <= end_date:
        day_end = current + timedelta(days=1)
        for batch in batches:
            payload = {
                "deviceSn": INVERTER_SN,
                "granularity": 1,
                "startAt": current.strftime("%Y-%m-%d"),
                "endAt": day_end.strftime("%Y-%m-%d"),
                "measurePoints": batch,
            }
            try:
                response = requests.post(url, json=payload, headers=headers, timeout=15)
                response.raise_for_status()
                res_data = response.json()
                if res_data.get("code") != "1000000":
                    _report_history_batch_error(batch, res_data)
                    continue
                for entry in res_data.get("dataList", []):
                    ts = entry.get("time")
                    if ts not in all_entries:
                        all_entries[ts] = entry
                    else:
                        existing = {i["key"] for i in all_entries[ts].get("itemList", [])}
                        for item in entry.get("itemList", []):
                            if item["key"] not in existing:
                                all_entries[ts]["itemList"].append(item)
            except Exception as e:
                print(f"  ERROR [fetch_historical_range /v1.0/device/history day={current} batch='{batch[0]}...']: {type(e).__name__}: {e}")
        current = day_end

    # Return sorted by timestamp
    return [all_entries[k] for k in sorted(all_entries.keys(), key=int)]

def save_records(records):
    """Saves a list of parsed telemetry records into SQLite.

    Only columns supplied by the API are inserted; missing fields are NULL.
    Sets complete='Y' when all expected fields are present, 'N' otherwise.
    Uses INSERT OR REPLACE so gap backfill can fill in previously NULL columns.

    Each record's raw field capture (record["raw"]) is scanned and only
    non-numeric values are stored in telemetry_text (one row per api_key,
    updated only when the value changes) so text fields — e.g. firmware
    strings and any future unknown fields — are persisted without duplicating
    the numeric data already in inverter_telemetry (design §6.4).
    """
    if not records:
        return 0

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    inserted_count = 0
    fetch_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    for item in records:
        device_time = item.get("device_timestamp")
        if not device_time:
            continue

        # 1) Known numeric columns -> inverter_telemetry
        try:
            data_cols = [c for c in EXPECTED_FIELDS if item.get(c) is not None]
            if data_cols:
                complete = 'Y' if len(data_cols) == len(EXPECTED_FIELDS) else 'N'

                placeholders = ", ".join(["?"] * (4 + len(data_cols)))
                cols_str = "device_timestamp, fetch_timestamp, inverter_sn, complete, " + ", ".join(data_cols)
                values = (device_time, fetch_time, item.get("inverter_sn", INVERTER_SN), complete) + \
                         tuple(item.get(c) for c in data_cols)
                cursor.execute(f'''
                    INSERT OR REPLACE INTO inverter_telemetry
                    ({cols_str})
                    VALUES ({placeholders})
                ''', values)
                if cursor.rowcount > 0:
                    inserted_count += 1
        except sqlite3.Error as e:
            print(f"  ERROR [save_records -> inverter_telemetry] ts={device_time}: {type(e).__name__}: {e}")

        # 2) Non-numeric raw fields -> telemetry_text (only on value change)
        raw = item.get("raw") or {}
        if raw:
            try:
                for api_key, val in raw.items():
                    if _is_numeric(val):
                        continue  # already stored in inverter_telemetry
                    cursor.execute(
                        'SELECT value FROM telemetry_text WHERE api_key = ?',
                        (api_key,))
                    row = cursor.fetchone()
                    if row is None or row[0] != val:
                        cursor.execute(
                            'INSERT OR REPLACE INTO telemetry_text '
                            '(api_key, value, updated_at) VALUES (?, ?, ?)',
                            (api_key, val, fetch_time))
            except sqlite3.Error as e:
                print(f"  ERROR [save_records -> telemetry_text] ts={device_time}: {type(e).__name__}: {e}")

    conn.commit()
    conn.close()
    return inserted_count

def parse_history_response(history_data):
    """Converts /v1.0/device/history granularity=1 response into flat records.

    Response format:
      { "dataList": [ { "time": "epoch_seconds", "itemList": [ {"key": ..., "value": ..., "unit": ...} ] } ] }

    Fields NOT returned by the API are left as None so save_records() can
    skip them (preventing silent zero-insertion).
    """
    if not history_data:
        return []

    records = []
    for entry in history_data:
        ts = entry.get("time")
        if not ts:
            continue

        device_time = datetime.fromtimestamp(int(ts)).strftime('%Y-%m-%d %H:%M:%S')
        record = {
            "device_timestamp": device_time,
            "inverter_sn": INVERTER_SN,
        }

        raw = {}
        for item in entry.get("itemList", []):
            key = item.get("key")
            if key is None:
                continue
            value = item.get("value")
            raw[key] = "" if value is None else str(value)
            if key in HISTORY_FIELD_MAP:
                record[HISTORY_FIELD_MAP[key]] = _to_number(value)

        record["raw"] = raw

        # Mark all expected fields as None (will be overwritten if API returned them)
        for col in EXPECTED_FIELDS:
            if col not in record:
                record[col] = None

        records.append(record)

    return records

def format_duration(delta):
    """Formats a timedelta into a human-readable string."""
    total_minutes = int(delta.total_seconds() // 60)
    days = total_minutes // 1440
    hours = (total_minutes % 1440) // 60
    minutes = total_minutes % 60
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes or not parts:
        parts.append(f"{minutes}m")
    return " ".join(parts)

def scan_and_fix_time_gaps(token, gap_threshold_minutes=GAP_THRESHOLD_MINUTES):
    """Finds periods missing data and executes historical backfills.

    Groups gaps by day so that each day's data is fetched from the API only once,
    even if multiple gaps exist within the same day.
    """
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    cursor.execute("SELECT device_timestamp FROM inverter_telemetry ORDER BY device_timestamp ASC")
    rows = cursor.fetchall()
    conn.close()

    if len(rows) < 2:
        return 0

    print("Analyzing timeline records for telemetry gaps...")

    # Collect all gaps
    gaps = []
    for i in range(len(rows) - 1):
        try:
            t1 = datetime.strptime(rows[i][0], '%Y-%m-%d %H:%M:%S')
            t2 = datetime.strptime(rows[i+1][0], '%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue

        gap = t2 - t1
        if gap > timedelta(minutes=gap_threshold_minutes):
            gap_start = t1.strftime('%Y-%m-%d %H:%M:%S')
            gap_end = t2.strftime('%Y-%m-%d %H:%M:%S')

            if gap_already_attempted(gap_start, gap_end):
                print(f"  ⏭️ Skipping already-attempted gap: {gap_start} -> {gap_end} ({format_duration(gap)})")
                continue

            print(f"  ⚠️ Found data gap: {gap_start} -> {gap_end} ({format_duration(gap)})")
            gaps.append((t1, t2, gap_start, gap_end))

    if not gaps:
        return 0

    # Group gaps by the set of days they span
    day_gaps = {}  # frozenset of dates -> list of (t1, t2, gap_start, gap_end)
    for t1, t2, gap_start, gap_end in gaps:
        days = set()
        current = t1.date()
        while current <= t2.date():
            days.add(current)
            current += timedelta(days=1)
        key = frozenset(days)
        day_gaps.setdefault(key, []).append((t1, t2, gap_start, gap_end))

    total_recovered = 0

    for days, gap_list in day_gaps.items():
        sorted_days = sorted(days)
        start_date = sorted_days[0]
        end_date = sorted_days[-1] + timedelta(days=1)

        days_label = ", ".join(d.strftime('%Y-%m-%d') for d in sorted_days)
        print(f"  Querying gap data for: {days_label} ({len(gap_list)} gap(s))")

        history_data = fetch_historical_range(token, start_date, end_date)
        if not history_data:
            print(f"  ⚠️ History API returned no data for {days_label}.")
            for _, _, gap_start, gap_end in gap_list:
                print(f"  ℹ️  Marking gap {gap_start} -> {gap_end} as no-data.")
                record_gap_attempt(gap_start, gap_end, 0)
            continue

        records = parse_history_response(history_data)
        if not records:
            print(f"  ⚠️ No records parsed from history API response for {days_label}.")
            for _, _, gap_start, gap_end in gap_list:
                print(f"  ℹ️  Marking gap {gap_start} -> {gap_end} as no-data.")
                record_gap_attempt(gap_start, gap_end, 0)
            continue

        day_recovered = save_records(records)
        total_recovered += day_recovered

        if day_recovered > 0:
            print(f"  ✅ Imported {day_recovered} records for {days_label}.")
            for _, _, gap_start, gap_end in gap_list:
                record_gap_attempt(gap_start, gap_end, day_recovered)
        else:
            print(f"  ⚠️ Backfill returned 0 new records for {days_label} (API may not have data).")
            for _, _, gap_start, gap_end in gap_list:
                print(f"  ℹ️  Marking gap {gap_start} -> {gap_end} as no-data.")
                record_gap_attempt(gap_start, gap_end, 0)

        time.sleep(1)

    return total_recovered

def complete_incomplete_records(token):
    """Re-fetches days that contain incomplete records and fills their NULL fields.

    A record is incomplete when `complete` is 'N' (or NULL) — e.g. one failed
    history-API batch call during backfill leaves a whole day with 5 NULL
    columns (see #104). The time-gap scanner never revisits such days because
    the timestamps exist, so without this pass the missing fields stay NULL
    forever (or the rows get deleted via --find-spurious/--delete-spurious).

    For each affected day the history API is re-queried via the existing
    fetch_historical_range()/parse_history_response() path and the fetched
    values are merged with fill-only semantics (see
    merge_history_into_incomplete()). Idempotent: with no incomplete rows no
    API call is made.
    """
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT device_timestamp FROM inverter_telemetry "
        "WHERE complete IS NULL OR complete = 'N' "
        "ORDER BY device_timestamp ASC")
    rows = cursor.fetchall()
    conn.close()

    if not rows:
        print("  No incomplete records found.")
        return 0

    # Group incomplete timestamps by day
    day_timestamps = {}  # 'YYYY-MM-DD' -> [device_timestamp, ...]
    for (ts,) in rows:
        try:
            day = datetime.strptime(ts, '%Y-%m-%d %H:%M:%S').strftime('%Y-%m-%d')
        except ValueError:
            continue
        day_timestamps.setdefault(day, []).append(ts)

    print(f"Found {len(rows)} incomplete record(s) across {len(day_timestamps)} day(s).")

    total_completed = 0
    total_remaining = 0

    for day in sorted(day_timestamps):
        pending = day_timestamps[day]
        print(f"  Querying history for {day} ({len(pending)} incomplete record(s))...")

        start_date = datetime.strptime(day, '%Y-%m-%d').date()
        end_date = start_date + timedelta(days=1)
        history_data = fetch_historical_range(token, start_date, end_date)
        records = parse_history_response(history_data) if history_data else []

        if not records:
            print(f"  ⚠️ History API returned no data for {day} — {len(pending)} record(s) left incomplete.")
            total_remaining += len(pending)
        else:
            completed, remaining = merge_history_into_incomplete(records, day)
            total_completed += completed
            total_remaining += remaining
            if remaining:
                print(f"  ⚠️ {remaining} record(s) still incomplete after merge for {day} "
                      f"(API data missing fields — eligible for --find-spurious/--delete-spurious).")
            else:
                print(f"  ✅ {completed} record(s) completed for {day}.")

        time.sleep(1)

    print(f"Completion done. Completed: {total_completed}, still incomplete: {total_remaining}.")
    return total_completed

def merge_history_into_incomplete(records, day):
    """Merges fetched history records into the incomplete rows of `day`.

    Fill-only semantics (design §7.6, #104):
      - only NULL columns are filled (COALESCE) — existing values are never
        overwritten,
      - `complete` is recomputed to 'Y' once all EXPECTED_FIELDS are present
        (this also self-heals stale 'N' flags), and `fetch_timestamp` is
        updated for rows that became complete.
    Returns (completed_count, remaining_count) for the day.
    """
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    cursor.execute(
        "SELECT device_timestamp FROM inverter_telemetry "
        "WHERE (complete IS NULL OR complete = 'N') AND date(device_timestamp) = ?",
        (day,))
    incomplete = {r[0] for r in cursor.fetchall()}

    fetch_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for rec in records:
        ts = rec.get("device_timestamp")
        if ts not in incomplete:
            continue
        data_cols = [c for c in EXPECTED_FIELDS if rec.get(c) is not None]
        if not data_cols:
            continue
        sets = ", ".join(f"{c} = COALESCE({c}, ?)" for c in data_cols)
        cursor.execute(
            f"UPDATE inverter_telemetry SET {sets} WHERE device_timestamp = ?",
            [rec[c] for c in data_cols] + [ts])

    # Recompute the complete flag now that fields are filled.
    null_check = " AND ".join(f"{c} IS NOT NULL" for c in EXPECTED_FIELDS)
    cursor.execute(
        f"UPDATE inverter_telemetry SET complete = 'Y', fetch_timestamp = ? "
        f"WHERE (complete IS NULL OR complete = 'N') AND date(device_timestamp) = ? "
        f"AND {null_check}",
        (fetch_time, day))
    completed = cursor.rowcount

    cursor.execute(
        "SELECT COUNT(*) FROM inverter_telemetry "
        "WHERE (complete IS NULL OR complete = 'N') AND date(device_timestamp) = ?",
        (day,))
    remaining = cursor.fetchone()[0]

    conn.commit()
    conn.close()
    return completed, remaining

def parse_date(date_str):
    """Parse a date string in multiple formats, returning a datetime at 00:00."""
    formats = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d %b %Y",
        "%d %B %Y",
        "%Y/%m/%d",
        "%d-%m-%Y",
        "%m/%d/%Y",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(date_str.strip(), fmt)
            return dt.replace(hour=0, minute=0, second=0)
        except ValueError:
            continue
    raise ValueError(f"Cannot parse date: '{date_str}'. Supported formats: YYYY-MM-DD, DD Mon YYYY, DD MMMM YYYY, etc.")

def fetch_since(token, since_dt):
    """Fetches all historical data from since_dt up to now, inserting into DB.

    Designed for initial data loads. Splits large ranges into 7-day chunks to
    stay within API limits. INSERT OR IGNORE handles duplicates gracefully.
    """
    init_database()
    end_dt = datetime.now()
    chunk_size = timedelta(days=7)

    current_start = since_dt
    total_fetched = 0
    total_inserted = 0

    while current_start < end_dt:
        chunk_end = min(current_start + chunk_size, end_dt)
        chunk_label = f"{current_start.strftime('%Y-%m-%d')} to {chunk_end.strftime('%Y-%m-%d')}"
        print(f"  Chunk: {chunk_label}")

        history_data = fetch_historical_range(token, current_start.date(), chunk_end.date())
        if history_data:
            records = parse_history_response(history_data)
            if records:
                inserted = save_records(records)
                total_fetched += len(records)
                total_inserted += inserted
                print(f"    Fetched {len(records)}, inserted {inserted}")
        else:
            print(f"    No data returned")

        current_start = chunk_end
        time.sleep(0.5)  # polite rate-limiting between chunks

    if total_inserted == 0:
        print(f"  No new data found. Total fetched: {total_fetched}, new records inserted: {total_inserted}")
    else:
        print(f"  ✅ Done. Total fetched: {total_fetched}, new records inserted: {total_inserted}")
    return total_fetched, total_inserted

def find_spurious_records():
    """Finds spurious rows in the database and stores them in spurious_records table.

    A row is spurious if:
      - cumulative_consumption is zero AND the previous row had a non-zero value, OR
      - complete='N' (incomplete data — the API didn't return all fields).
    Consecutive spurious rows are all collected.
    """
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    # Fetch all data for comprehensive analysis
    cursor.execute("""
        SELECT device_timestamp,
               cumulative_consumption,
               complete
        FROM inverter_telemetry
        ORDER BY device_timestamp ASC
    """)
    rows = cursor.fetchall()
    conn.close()

    if len(rows) < 2:
        print("Not enough records to detect spurious data.")
        return 0

    spurious = []  # list of (device_timestamp, cumulative_consumption, previous_cumulative_consumption, reason)
    in_spurious_run = False

    for i in range(len(rows)):
        ts, cum, complete = rows[i]
        prev_cum = rows[i - 1][1] if i > 0 else None

        # Check for zero-value reset (cumulative_consumption went non-zero -> zero)
        if prev_cum is not None and prev_cum != 0 and cum == 0:
            in_spurious_run = True
            spurious.append((ts, cum, prev_cum, "zero-reset"))
        # Check for incomplete data (complete='N')
        elif in_spurious_run is False and complete == 'N':
            # New spurious run: incomplete record after a complete one
            in_spurious_run = True
            spurious.append((ts, cum, prev_cum, "incomplete-data"))
        elif in_spurious_run and complete == 'N':
            # Consecutive spurious row
            spurious.append((ts, cum, prev_cum, "incomplete-data"))
        else:
            # Valid row; end of a spurious run
            in_spurious_run = False

    if not spurious:
        print("No spurious records found.")
        return 0

    # Store in spurious_records table
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM spurious_records")
    fetch_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    cursor.executemany('''
        INSERT INTO spurious_records (device_timestamp, cumulative_consumption, previous_cumulative_consumption, identified_at)
        VALUES (?, ?, ?, ?)
    ''', [(ts, cum, prev_cum, fetch_time) for ts, cum, prev_cum, _ in spurious])
    conn.commit()
    conn.close()

    reason_counts = {}
    for _, _, _, reason in spurious:
        reason_counts[reason] = reason_counts.get(reason, 0) + 1

    print(f"Found {len(spurious)} spurious record(s) in the database.")
    for reason, count in sorted(reason_counts.items()):
        print(f"  {count}x {reason}")
    if spurious:
        print(f"  First spurious: {spurious[0][0]} ({spurious[0][3]})")
        print(f"  Last  spurious: {spurious[-1][0]} ({spurious[-1][3]})")
    return len(spurious)


def delete_spurious_records():
    """Deletes spurious records from inverter_telemetry using the spurious_records table."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    # Check if there are any spurious records
    cursor.execute("SELECT COUNT(*) FROM spurious_records")
    count = cursor.fetchone()[0]
    if count == 0:
        print("No spurious records found. Run --find-spurious first.")
        conn.close()
        return 0

    print(f"Found {count} spurious record(s) in spurious_records table.")
    print("Deleting...")

    cursor.execute("DELETE FROM inverter_telemetry WHERE device_timestamp IN (SELECT device_timestamp FROM spurious_records)")
    deleted = cursor.rowcount

    # Clean up the spurious_records table
    cursor.execute("DELETE FROM spurious_records")

    conn.commit()
    conn.close()
    print(f"Deleted {deleted} record(s) from the database.")
    return deleted


def detect_new_columns(measure_points):
    """Returns API field codes present in the API but absent from the known map.

    These are 'new' fields the script does not yet map to a DB column. Text
    (non-numeric) values are not lost — they are captured in telemetry_text on
    each refresh when they change (design §6.4) — the update pass merely
    surfaces them for review.
    """
    known = set(HISTORY_FIELD_MAP.keys())
    return sorted(set(measure_points) - known)


def compare_column_metadata(measure_points):
    """Compares the measure-points catalog against the stored column_metadata (§9.3).

    Per DB column the alias rule decides what should be stored: the code the
    API currently returns (newest alias in map order wins; original-name
    fallback when no alias is returned, §5.8). Returns a list of
    human-readable difference lines — an empty list means the stored metadata
    already matches the catalog (nothing for -u to apply).
    """
    available = set(measure_points)

    # Alias rule (§5.8/§9.3) — same selection as populate_column_metadata().
    codes_by_column = {}
    for api_code, db_col in HISTORY_FIELD_MAP.items():
        codes_by_column.setdefault(db_col, []).append(api_code)
    preferred = {}
    for col, codes in codes_by_column.items():
        if len(codes) > 1:
            preferred[col] = next((c for c in reversed(codes) if c in available), codes[0])
        else:
            preferred[col] = codes[0]

    conn = sqlite3.connect(DB_NAME)
    try:
        stored = dict(conn.execute(
            "SELECT column_name, api_field_code FROM column_metadata "
            "WHERE api_field_code IS NOT NULL").fetchall())
    except sqlite3.Error:
        stored = {}
    finally:
        conn.close()

    diffs = []
    for col in sorted(preferred):
        code = preferred[col]
        if col not in stored:
            diffs.append(f"new column: {col} -> {code}")
        elif stored[col] != code:
            diffs.append(f"{col}: {stored[col]} -> {code} (renamed/alias change)")

    # Columns present in stored metadata but whose aliases are all absent from
    # the catalog (entry no longer in catalog / removed). Metadata-only columns
    # have no api_field_code and are excluded from `stored`.
    for col, stored_code in sorted(stored.items()):
        codes = codes_by_column.get(col, [stored_code])
        if not any(c in available for c in codes):
            diffs.append(f"{col}: {stored_code} no longer in catalog")

    return diffs


def report_versions():
    """Reports the API/protocol/firmware version identifiers from telemetry_text.

    The identifiers (ProtocolVersion, MAIN, HMI) are captured in telemetry_text
    on every refresh (§6.4), so no data fetch is needed. Prints a fallback
    when no data has been captured yet.
    """
    version_keys = ["ProtocolVersion", "MAIN", "HMI"]
    stored = {}
    try:
        conn = sqlite3.connect(DB_NAME)
        try:
            rows = conn.execute(
                "SELECT api_key, value FROM telemetry_text WHERE api_key IN (?, ?, ?)",
                version_keys).fetchall()
            stored = dict(rows)
        finally:
            conn.close()
    except sqlite3.Error:
        stored = {}
    found = [(k, stored[k]) for k in version_keys if k in stored]
    if found:
        for k, v in found:
            print(f"    {k}: {v}")
    else:
        print("    (no data captured yet)")


def run_metadata_pass(token, apply):
    """Runs the metadata maintenance pass shared by -m (check) and -u (update) — §7.2.

    Fetches the measure-points catalog, compares it against the stored
    column_metadata, and reports new/unknown catalog entries, differences,
    and version identifiers. Never fetches measurements (latest/history) and
    never scans/backfills gaps — data ingestion is the default refresh's job
    alone (§7.1). With apply=False (-m) nothing is written; with apply=True
    (-u) the comparison result is upserted into column_metadata (§9.3).
    """
    mode = "update" if apply else "meta"
    print(f"  [{mode}] Fetching measure-point catalog...")
    measure_points = fetch_measure_points(token)
    if not measure_points:
        print(f"  [{mode}] \u26a0\ufe0f Could not fetch measure points — column metadata not checked.")
        return

    unmapped = sorted(set(measure_points) - set(HISTORY_FIELD_MAP))
    if unmapped:
        print(f"  [{mode}] \u2139\ufe0f  {len(unmapped)} catalog entrie(s) not mapped to any column: "
              f"{', '.join(unmapped)}")

    new_cols = detect_new_columns(measure_points)
    if new_cols:
        print(f"  [{mode}] {len(new_cols)} new/unknown API field(s) "
              f"(non-numeric values captured in telemetry_text):")
        for c in new_cols:
            print(f"    - {c}")
    else:
        print(f"  [{mode}] No new/unknown API columns detected.")

    diffs = compare_column_metadata(measure_points)
    if diffs:
        print(f"  [{mode}] Metadata changes ({len(diffs)}):")
        for line in diffs:
            print(f"    - {line}")
        if apply:
            populate_column_metadata(token, measure_points, report_unmapped=False)
            print(f"  [{mode}] \u2705 column_metadata updated.")
        else:
            print(f"  [{mode}] Run `python3 deye-logger.py -u` to apply the metadata update.")
    else:
        print(f"  [{mode}] No metadata changes.")

    print(f"  [{mode}] Version check:")
    report_versions()


def main():
    print("-----------------------------------------------------------")
    print(f"Deye Cloud Telemetry Loader {SCRIPT_VERSION}")
    parser = argparse.ArgumentParser(
        description="Deye Solar Inverter Logger — fetches telemetry from DeyeCloud into a local SQLite database. "
                    "On each run, detects time gaps in stored data and automatically backfills them "
                    "from the history API. Gaps with no available data are marked as attempted and not retried.")
    parser.add_argument("--fetch-since", type=str, help="Bulk import historical data from the given date up to now (e.g. '27 May 2026'). "
                        "Splits into 7-day chunks to respect API limits.")
    parser.add_argument("-g", "--gap", type=int, default=GAP_THRESHOLD_MINUTES,
                        help=f"Minimum gap duration in minutes to trigger backfill (default: {GAP_THRESHOLD_MINUTES})")
    parser.add_argument("-fs", "--find-spurious", action="store_true",
                        help="Find spurious records (zero-value resets or incomplete/NULL data from API) and store them for deletion.")
    parser.add_argument("-ds", "--delete-spurious", action="store_true",
                        help="Delete spurious records previously identified by --find-spurious.")
    parser.add_argument("-m", "--meta", action="store_true",
                        help="Metadata check only: compare the measure-points catalog against column_metadata, "
                             "report differences, new/unknown columns and versions — no writes, no data fetch.")
    parser.add_argument("-u", "--update", action="store_true",
                        help="Metadata update: same check as -m, then write the result to column_metadata. "
                             "Neither -m nor -u fetches measurements or scans/backfills gaps.")
    parser.add_argument("-ci", "--complete-incomplete", action="store_true",
                        help="Re-fetch days with incomplete records (complete='N') and fill their NULL fields "
                             "from the history API (fill-only merge — existing values are never overwritten).")
    parser.add_argument("--force", action="store_true",
                        help="Override lock file — clear stale or active lock and proceed.")
    parser.add_argument("-db", type=str, default=None,
                        help="Path to the SQLite database (default: deye_solar_data.db in same dir as script, or DB_NAME from .env)")
    args = parser.parse_args()

    # Resolve DB path: CLI arg (-db) > .env DB_NAME > fallback default
    # All relative paths are resolved against the script's directory
    global DB_NAME
    if args.db:
        DB_NAME = os.path.abspath(args.db) if not os.path.isabs(args.db) else args.db
    elif os.getenv("DB_NAME"):
        env_db = os.getenv("DB_NAME")
        DB_NAME = os.path.normpath(os.path.join(SCRIPT_DIR, env_db)) if not os.path.isabs(env_db) else env_db
    else:
        DB_NAME = DEFAULT_DB_NAME

    # ── Lock file management ──────────────────────────────────
    # Register signal handlers before any lock acquisition
    signal.signal(signal.SIGTERM, _lock_cleanup)
    signal.signal(signal.SIGINT, _lock_cleanup)

    try:
        if args.force:
            _force_lock()
        else:
            if not _acquire_lock():
                sys.exit(1)

        print(f"Database: {DB_NAME}")
        init_database()

        if args.find_spurious:
            find_spurious_records()
            return

        if args.delete_spurious:
            delete_spurious_records()
            return

        token = get_access_token()
        if not token:
            print("Failed to acquire access token.")
            return

        # Metadata maintenance pass — -m (check only) / -u (check + update).
        # Branches before any data fetch: neither flag fetches measurements or
        # scans/backfills gaps — that is the default refresh's job alone
        # (design §7.1/§7.2).
        if args.meta or args.update:
            run_metadata_pass(token, apply=args.update)
            return

        if args.fetch_since:
            try:
                since_dt = parse_date(args.fetch_since)
            except ValueError as e:
                print(f"Error: {e}")
                return
            fetch_since(token, since_dt)
            return

        if args.complete_incomplete:
            complete_incomplete_records(token)
            return

        print(f"Fetching latest telemetry... (gap threshold: {args.gap} min)")
        total_new = 0
        latest = fetch_latest_data(token)
        if latest:
            new_entry = save_records([latest])
            total_new += new_entry
            if new_entry:
                print(f"  ✅ Captured telemetry at {latest['device_timestamp']}.")
                gp = latest.get('grid_power') or 0
                lp = latest.get('load_power') or 0
                sp = latest.get('total_dc_power') or 0
                de = latest.get('daily_energy') or 0
                te = latest.get('total_energy') or 0
                ip = latest.get('current_power') or 0
                print(f"     Grid: {gp:>7.0f} W | Load: {lp:>7.0f} W | Solar: {sp:>7.0f} W")
                print(f"     Daily: {de:>7.1f} kWh | Total: {te:>7.1f} kWh | Inv: {ip:>7.0f} W")
            else:
                print("  ℹ️  No new data - record already exists in database.")
        else:
            print("  ❌ No data returned from API.")

        total_new += scan_and_fix_time_gaps(token, args.gap)

        if total_new == 0:
            print("No new data found.")
        else:
            print(f"Done. New records inserted: {total_new}")
    finally:
        _release_lock()

if __name__ == "__main__":
    main()
