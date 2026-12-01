# Deye Cloud — Design Document

**Version:** 3.4

---

## 1. Overview

The Deye Cloud logger is a Python script (`deye-logger.py`) that fetches telemetry data from the [DeyeCloud API](https://deyecloud.com) and stores it in a local SQLite database. It supports five operational modes:

1. **Normal operation** — fetch latest telemetry and auto-backfill time gaps.
2. **Historical bulk import** — `--fetch-since` for initial data loads.
3. **Metadata maintenance** — `-m` (check only) / `-u` (check + update) compare the measure-points catalog against `column_metadata`, report differences, new/unknown columns and versions; neither fetches measurements or scans/backfills gaps.
4. **Spurious data management** — `--find-spurious` / `--delete-spurious` to detect and remove corrupted records.
5. **Incomplete data completion** — `--complete-incomplete` repairs `complete='N'` records by re-fetching the affected days and filling their NULL fields (fill-only merge).

Command-line arguments:

- `--fetch-since <date>` — bulk import from date
- `-g, --gap <minutes>` — min gap to trigger backfill (default `3`)
- `-m, --meta` — metadata check only: compare catalog vs `column_metadata`, report differences/new columns/versions; no writes, no data fetch
- `-u, --update` — metadata update: same check as `-m`, then write result to `column_metadata`; no data fetch
- `-ci, --complete-incomplete` — re-fetch days with incomplete records and fill their NULL fields (fill-only merge)
- `-fs, --find-spurious` — detect spurious records
- `-ds, --delete-spurious` — delete spurious records
- `--force` — override lock file
- `-db <path>` — path to SQLite database

Full reference: §8.

## 2. Architecture

```
┌─────────────┐    HTTP POST    ┌───────────────────┐
│ deye-logger ├─────────────────│  DeyeCloud API    │
│  (Python)   │   Bearer token  │  (eu1-developer)  │
└──────┬──────┘                 └───────────────────┘
       │
       │ SQLite3 (local file)
       ▼
┌─────────────────────────────────────────┐
│  SQLite Database                        │
│  - inverter_telemetry                   │
│  - gap_attempts                         │
│  - spurious_records                     │
│  - _schema_migrations                   │
└─────────────────────────────────────────┘
```

### 2.1 Authentication Flow

```
POST /v1.0/account/token  { appSecret, email, password }
Response: { "code": "1000000", "accessToken": "..." }
```

The script authenticates with each run using email + SHA-256 hashed password. The access token is short-lived and not cached.

### 2.2 Data Flow

```
┌──────────────────────┐
│  get_access_token()  │
└──────────┬───────────┘
           │
     ┌─────┴───────────────────────────────────────────────────┐
     │ mode select                                             │
     ├─ -m/-u (metadata only) ──→ fetch measurePoints          │
     │                             compare vs column_metadata  │
     │                             report diffs/new cols/vers │
     │                             -u only: upsert metadata    │
     │                             (no latest/history/gaps)   │
     ├─ --fetch-since ──→ bulk import history (7-day chunks)   │
     ├─ -fs/-ds ──→ spurious detect/delete                     │
     ├─ -ci ──→ complete incomplete records                    │
     └─ default (refresh) ──→ fetch_latest_data()              │
                               save_records()                  │
                               scan_and_fix_time_gaps()        │
```

## 3. Configuration

### 3.1 Environment Variables (`.env`)

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `DEYE_APP_ID` | Yes | — | DeyeCloud developer `appId` |
| `DEYE_APP_SECRET` | Yes | — | DeyeCloud developer `appSecret` |
| `DEYE_EMAIL` | Yes | — | DeyeCloud account email |
| `DEYE_PASSWORD` | Yes | — | **SHA-256 hash** of DeyeCloud password |
| `DEYE_INVERTER_SN` | Yes | — | Inverter serial number |
| `DEYE_BASE_URL` | No | `https://eu1-developer.deyecloud.com` | API base URL |
| `DB_NAME` | No | `deye_solar_data.db` (same dir) | Path to SQLite database |
| `DEYE_SCRIPT_DIR` | No | Project root | Override `SCRIPT_DIR` for testing (defaults to project root) |

### 3.2 Script Constants

| Constant | Default | Description |
|---|---|---|
| `GAP_THRESHOLD_MINUTES` | `3` | Min gap (minutes) to trigger backfill |

### 3.3 CLI Overrides

Database path resolution priority (highest first):

1. `-db <path>` CLI flag
2. `.env` `DB_NAME`
3. `deye_solar_data.db` in script directory

## 4. API Endpoints

| Endpoint | Method | Purpose |
| --- | --- | --- |
| `/v1.0/account/token` | POST | Authentication |
| `/v1.0/device/latest` | POST | Realtime telemetry (45 fields) |
| `/v1.0/device/history` | POST | Historical data (gap backfill & bulk import) |

### 4.1 History API Granularity

| Value | Meaning | Date format | Measure points |
| --- | --- | --- | --- |
| `1` | Intraday (~1 min) | `YYYY-MM-DD` | Required (max 5) |
| `2` | Daily summary | `YYYY-MM-DD` | Must be null |
| `3` | Monthly summary | `YYYY-MM` | Must be null |
| `4` | Yearly summary | `YYYY` | Must be null |

### 4.2 Measure Point Batching

45 fields are split into 9 batches of 5 (API limit). Batches are defined as
groups of **DB columns** (`HISTORY_COLUMN_BATCHES`); the API name actually
requested for each column is resolved at fetch time by
`build_history_batches()`:

- if `column_metadata.api_field_code` is stored for the column (refreshed by
  `-m`/`-u`, §9.3) that name is used — i.e. the alias the API **currently
  returns**;
- otherwise (fresh DB, metadata not fetched yet) the newest alias in
  `HISTORY_FIELD_MAP` for the column is used.

So after a Deye rename (§5.8) the history request follows the alias map +
one `-m` run — the batching itself never needs editing (request names as of
3.3 shown):

| Batch | Requested names (current aliases) |
| --- | --- |
| 1 | `DailyActiveProduction`, `TotalActiveProduction`, `InverterOutputPowerL1L2`, `SOC`, `BatteryVoltage` |
| 2 | `BatteryCurrent`, `TotalGridPower`, `GridVoltageL1L2`, `GridFrequency`, `DCPowerPV2` |
| 3 | `DCVoltagePV1`, `DCCurrentPV1`, `DCPowerPV1`, `DCVoltagePV2`, `DCCurrentPV2` |
| 4 | `UPSLoadPower`, `DCVoltagePV3`, `DCCurrentPV3`, `DCPowerPV3`, `TotalDCInputPower` |
| 5 | `TotalConsumptionPower`, `CumulativeConsumption`, `DailyConsumption`, `BatteryPower`, `TotalChargeEnergy` |
| 6 | `TotalDischargeEnergy`, `DailyChargingEnergy`, `DailyDischargingEnergy`, `CumulativeGridFeedIn`, `CumulativeEnergyPurchased` |
| 7 | `DailyGridFeedIn`, `DailyEnergyPurchased`, `LoadVoltageL1L2`, `GridCurrentL1L2`, `ExternalCTPowerL1L2` |
| 8 | `BatteryRatedCapacity`, `Temperature- Battery`, `DC Temperature`, `AC Temperature`, `RatedPower` |
| 9 | `GeneratorFrequency`, `GenVoltage`, `TotalProductionGenerator`, `ACVoltageRUA`, `ACCurrentRUA` |

## 5. API Quirks & Workarounds

### 5.1 Endpoint Naming

The history endpoint is `/v1.0/device/history`, **not** `/v1.0/device/historyRaw` (which returns 500).

### 5.2 Parameter Format

- History API uses string dates (`YYYY-MM-DD`) in `startAt`/`endAt` — epoch millis are rejected.
- Realtime API uses epoch timestamps.

### 5.3 Measure Point Limit (5 per call)

The intraday endpoint returns `"list too long"` if more than 5 measure points are requested. The script batches 45 fields into 9 groups of 5, then merges results by timestamp.

### 5.4 1440-Point Silent Cap

The API silently caps responses at ~1440 data points (one day at 1-min granularity). Multi-day queries return only the first day. Workaround: iterate day-by-day in `fetch_historical_range()`.

### 5.5 Measure Point Names

The history API uses string names (e.g. `"SOC"`, `"BatteryVoltage"`), not numeric IDs. Names are retrieved from `/v1.0/device/measurePoints`. The catalog is the authoritative list of currently valid names — names removed or renamed by Deye stop working for **all** dates (§5.8, §5.9).

### 5.6 Bearer Token Casing

Both `Bearer` and `bearer` work in the `Authorization` header.

### 5.7 Superset of Fields — Non-Numeric & Unknown Fields

The `/v1.0/device/latest` and `/v1.0/device/history` endpoints return a
**superset** of measure points, not a fixed set. The realtime endpoint has been
observed to return 58 fields (the design originally assumed 45), and the set
changes as Deye adds new measure points.

Some returned fields are **non-numeric strings** — firmware/software version
identifiers — and are not telemetry. Observed examples (as of 2026-09):

| API key | Example value | Meaning |
| --- | --- | --- |
| `MAIN` | `9028-1727` | Main firmware version string |
| `HMI` | `0000-C381` | HMI firmware version string |

The history endpoint returns these metadata fields even when they are not
requested via `measurePoints`.

Because the field set and value types are not guaranteed, the ingestion script
must treat each response as an **untrusted superset**: numeric conversion is
best-effort (see §6.4), non-numeric fields are persisted in `telemetry_text`
(§6.4), and the script must never assume that all values are numeric or that
the field list matches a known map.

### 5.8 Measure Point Rename — `TotalGeneratorProduction` → `TotalProductionGenerator`

As of **2026-10-25 00:01**, DeyeCloud no longer returns `TotalGeneratorProduction` —
the measure point was renamed to `TotalProductionGenerator` (same value shape:
a constant lifetime generator-production counter). Both names are mapped to
`total_generator_production` (§6.1). Observed API behaviour (verified
2026-12-01, #105):

- **The old name is globally invalid**: requesting
  `TotalGeneratorProduction` is explicitly rejected with
  `code 2104007 'measure point invalid'` — **including for pre-rename dates**.
  Deye re-keyed historical data under the new name.
- **The new name serves all history**: `TotalProductionGenerator` returns
  pre-rename dates too (2026-10-24 → 720 points).

No API version change accompanied the rename (endpoints stayed at `/v1.0/...`),
so version-based gating is not possible; renames are detected operationally:
`-m`/`-u` reports catalog entries that map to no known column (§9.3), and a
batch rejected with `code 2104007` makes `fetch_historical_range()` print a
one-shot, actionable warning — add the new name to the alias map, run `-m`
to update the column metadata, re-run `-ci` to repair — instead of a repeated
generic error. The request path follows §4.2 (metadata-driven names), so
after the alias map + `-m` the repair needs no further code change;
`--complete-incomplete` (§7.6) then repairs the affected rows.

(3.1 mapped both names in the parse path but the request batch still sent
only the old name, so `-ci` could repair nothing; 3.2 hard-coded the new name
plus a legacy batch — which the API rejects outright with 2104007; 3.3 makes
the request path alias/metadata-driven.)

### 5.9 Invalid Measure Points Are Explicitly Rejected

A history request that names an unknown or removed measure point returns
HTTP 200 with `code 2104007`, `msg 'measure point invalid'` and an empty
`dataList` (verified 2026-12-01: the pre-rename
`TotalGeneratorProduction` is rejected for **every** date, #105). Only the
failed batch is affected — the other batches still return their data — but
the affected column stays NULL on every record until the request uses a
valid name again. `fetch_historical_range()` recognises `2104007` and prints
a one-shot, actionable warning (add the new alias → `-m` → `-ci`, §5.8)
rather than a repeated generic per-day error.

## 6. Data Model

### 6.1 Field Mapping

The script maps DeyeCloud API keys to database columns using two dictionaries:

- **`FIELD_MAP`**: DB column → list of possible API key names (fallback chain, used for realtime data; the first name returned by the API wins).
- **`HISTORY_FIELD_MAP`**: API key → DB column (direct mapping, used for history data).

A DB column may be reachable via **several API field codes** (aliases) when
Deye renames a measure point (§5.8): `FIELD_MAP` keeps the old name first, and
`HISTORY_FIELD_MAP` maps every alias to the same column. `column_metadata`
stores the alias the API **currently returns** (§9.3).

A record is marked `complete='Y'` when all 45 `EXPECTED_FIELDS` are present, otherwise `complete='N'`.

Numeric conversion is **best-effort** via a `_to_number()` helper: a value that
parses to a float is stored as a float, any other value (empty, `None`, or a
non-numeric string such as `MAIN` = `9028-1727`) resolves to `None` and never
raises. This keeps ingestion robust to the non-numeric and unknown fields
returned by the API (see §5.7 and §6.4).

### 6.2 Key Fields (Spurious Detection)

Fields checked to determine if a response is likely spurious:
`total_energy`, `daily_energy`, `grid_power`, `total_dc_power`, `total_consumption_power`

### 6.3 Database Tables

#### `inverter_telemetry`

| Column | Type | Description |
| --- | --- | --- |
| `device_timestamp` | TEXT (PK) | Inverter timestamp |
| `fetch_timestamp` | TEXT | Local fetch timestamp |
| `inverter_sn` | TEXT | Inverter serial number |
| `complete` | TEXT | `Y` / `N` (CHECK constraint) |
| `daily_energy` | REAL | Today's production (kWh) |
| `total_energy` | REAL | Lifetime production (kWh) |
| `current_power` | REAL | Inverter output power (W) |
| `battery_soc` | REAL | Battery SoC (%) |
| `battery_voltage` | REAL | Battery voltage (V) |
| `battery_current` | REAL | Battery current (A, - = charging) |
| `grid_power` | REAL | Net grid exchange (W) |
| `grid_voltage` | REAL | Grid voltage L1-L2 (V) |
| `grid_frequency` | REAL | Grid frequency (Hz) |
| `pv1_voltage/current/power` | REAL | PV string 1 (V/A/W) |
| `pv2_voltage/current/power` | REAL | PV string 2 (V/A/W) |
| `load_power` | REAL | UPS/backup load (W) |
| `pv3_voltage/current/power` | REAL | PV string 3 (V/A/W) |
| `total_dc_power` | REAL | Total DC input (W) |
| `total_consumption_power` | REAL | Total home consumption (W) |
| `cumulative_consumption` | REAL | Lifetime home consumption (kWh) |
| `daily_consumption` | REAL | Today's consumption (kWh) |
| `battery_power` | REAL | Battery net power (W, - = charging) |
| `total_charge_energy` | REAL | Lifetime charging (kWh) |
| `total_discharge_energy` | REAL | Lifetime discharging (kWh) |
| `daily_charging_energy` | REAL | Today's charging (kWh) |
| `daily_discharging_energy` | REAL | Today's discharging (kWh) |
| `cumulative_grid_feed_in` | REAL | Lifetime energy sold to grid (kWh) |
| `cumulative_energy_purchased` | REAL | Lifetime energy bought from grid (kWh) |
| `daily_grid_feed_in` | REAL | Today's grid feed-in (kWh) |
| `daily_energy_purchased` | REAL | Today's grid purchase (kWh) |
| `load_voltage` | REAL | UPS load voltage (V) |
| `grid_current` | REAL | Grid current (A) |
| `external_ct_power` | REAL | External CT power (W) |
| `battery_rated_capacity` | REAL | Battery rated capacity (Ah) |
| `battery_temp` | REAL | Battery temperature (°C) |
| `dc_temp` | REAL | DC converter temperature (°C) |
| `ac_temp` | REAL | AC converter temperature (°C) |
| `generator_frequency` | REAL | Generator frequency (Hz) |
| `generator_voltage` | REAL | Generator voltage (V) |
| `total_generator_production` | REAL | Lifetime generator production (kWh) |
| `ac_voltage` | REAL | AC output phase R voltage (V) |
| `ac_current` | REAL | AC output phase R current (A) |
| `rated_power` | REAL | Inverter rated power (W) |

Index: `idx_timestamp` on `device_timestamp`, `idx_complete` on `complete`.

#### `telemetry_text`

Captures **only non-numeric** values returned by the Deye Cloud API (e.g.
`MAIN`, `HMI` firmware strings) and any future text fields the script does not
yet know about. Numeric values are never stored here — they already live in
`inverter_telemetry`. One row per `api_key`, updated only when the value
changes.

| Column | Type | Description |
| --- | --- | --- |
| `api_key` | TEXT (PK) | Raw DeyeCloud field code (e.g. `MAIN`, `HMI`) |
| `value` | TEXT | Latest non-numeric value, exactly as returned |
| `updated_at` | TEXT | Timestamp when the value last changed |

#### `gap_attempts`

Tracks which gaps have been attempted for backfill (prevents re-querying).

| Column | Type | Description |
| --- | --- | --- |
| `gap_start` | TEXT (PK) | Gap start timestamp |
| `gap_end` | TEXT (PK) | Gap end timestamp |
| `attempted_at` | TEXT | When the attempt was made |
| `records_imported` | INTEGER | Records imported (0 = no data available) |

#### `spurious_records`

Stores records identified as spurious before deletion.

| Column | Type | Description |
| --- | --- | --- |
| `device_timestamp` | TEXT (PK) | Timestamp of spurious record |
| `cumulative_consumption` | REAL | The spurious zero value |
| `previous_cumulative_consumption` | REAL | Non-zero value from previous row |
| `identified_at` | TEXT | When detection occurred |

#### `column_metadata`

Stores column metadata (names, labels, units, descriptions, API field codes) fetched from the DeyeCloud API during initialization. This table is the source of truth for all column display information served by the backend's `/api/columns` endpoint. The deye-logger script populates this table at startup.

| Column | Type | Description |
| --- | --- | --- |
| `column_name` | TEXT (PK) | Internal database column name (e.g., `daily_energy`) |
| `display_label` | TEXT | Human-readable label with units (e.g., `Daily Energy (kWh)`) |
| `is_numeric` | INTEGER | `1` if the column contains numeric data, `0` otherwise |
| `unit` | TEXT | Unit of measurement (e.g., `kWh`, `V`, `W`, `%`), empty string if none |
| `api_field_code` | TEXT | Original DeyeCloud API field code (e.g., `DailyActiveProduction`) |
| `description` | TEXT | Optional human-readable description of the column |
| `sort_order` | INTEGER | Display order in UI (0 = first) |

Known migrations: `telemetry_sorted`, `gap_attempts_cleared`, `spurious_records_cleared`, `column_metadata`, `telemetry_text`.

### 6.4 Text Field Capture (`telemetry_text`)

Non-numeric fields returned by the Deye Cloud API — e.g. firmware strings
(`MAIN`, `HMI`) and any future text fields the script does not yet know about
— are persisted in the `telemetry_text` table (§6.3).

- **Non-numeric only**: values that parse as a float belong in
  `inverter_telemetry` and are **not** duplicated into `telemetry_text`.
- **One row per `api_key`** — the latest value and the time it last changed.
- **Change-driven**: a row is inserted (or replaced) only when the value for a
  key **differs** from the previously stored value; unchanged values are
  skipped.
- Numeric time-series display and queries are unaffected — they remain driven
  by `inverter_telemetry` / `column_metadata`.

This keeps the script robust to API changes: a new or non-numeric field is
captured in `telemetry_text` rather than dropped or causing the fetch to fail,
without duplicating the numeric data already in `inverter_telemetry`.

## 7. Operational Modes

### 7.1 Refresh Cycle (default)

The default run (no flags) is a **fast data-only refresh**. This is the path the
backend invokes on every frontend refresh click (`POST /api/refresh` runs
`python3 deye-logger.py` with no arguments), so it must stay fast. It brings
only the **time-series data** up to date and does **not** touch column metadata
or perform any "check for changes" work.

```bash
python deye-logger.py [-g MINUTES] [-db PATH] [--force]
```

1. Check for lock file (`deye_refresh.lock`).
   - If present and PID alive → exit with error (use `--force` to override).
   - If present and PID dead → log warning, remove stale lock, continue.
   - If absent → create lock file with PID and start timestamp.
2. Fetch latest telemetry via `/v1.0/device/latest`.
3. Save to database — known numeric columns to `inverter_telemetry` (`INSERT OR REPLACE`), and **non-numeric** fields to `telemetry_text`, only when the value for a key changed (§6.4).
4. Scan for time gaps > threshold.
5. For each gap, query history API (grouped by day) and backfill.
6. Mark each gap as attempted (even if no data returned).

**The refresh cycle does not** call `/v1.0/device/measurePoints`, refresh
`column_metadata`, or detect new columns / version changes — that work belongs
to the metadata maintenance pass (§7.2) to keep refresh fast.

### 7.2 Metadata Maintenance Pass (`-m` / `--meta`, `-u` / `--update`)

`-m` and `-u` are the **same metadata pass**: fetch the measure-points catalog,
compare it against `column_metadata`, report differences (new entries, entries
no longer in the catalog, renamed/alias changes, unmapped entries per §9.3),
report new/unknown columns and version identifiers. The only difference is that
`-u` writes the result to the database; `-m` performs no writes.

**Neither `-m` nor `-u` fetches measurements or scans/backfills gaps** — data
ingestion is the default refresh's job alone (§7.1). Both still acquire the
lock and obtain an access token.

```bash
python deye-logger.py -m        # check only
python deye-logger.py -u        # check + update
```

| Flag | Data (latest/gaps) | measurePoints fetch | column_metadata | New-column detection | Version report |
| --- | --- | --- | --- | --- | --- |
| default | ✅ | ❌ | ❌ | ❌ | ❌ |
| `-m` | ❌ | ✅ | **check only** (no writes) | ✅ | ✅ |
| `-u` | ❌ | ✅ | **update** (§9.3 alias rule) | ✅ | ✅ |

- **`-m` — check only**: fetch `/v1.0/device/measurePoints`, compare against
  `column_metadata`, report differences (new entries, renamed/alias changes,
  unmapped entries per §9.3), report new/unknown columns and versions. If there
  are no differences: print "no metadata changes". If there are: list them and
  prompt: *"run `python3 deye-logger.py -u` to apply the metadata update."*
- **`-u` — update**: same comparison + reports, then upsert `column_metadata`
  (alias rule §9.3).
- **Version report** reads `MAIN`/`HMI`/`ProtocolVersion` from `telemetry_text`
  (captured on every refresh, §6.4), with a "no data captured yet" fallback —
  no data fetch required.

New/unknown API field codes (not mapped to a known DB column) are logged for
review; their non-numeric values are already captured in `telemetry_text` on
each refresh when they change (§6.4).

### 7.3 Historical Bulk Import

```bash
python deye-logger.py --fetch-since "1 July 2026"
```

Splits the range into 7-day chunks (API rate limit). Each chunk queries day-by-day, batch-by-batch. Duplicate detection is handled by `INSERT OR IGNORE` via the `device_timestamp` primary key.

### 7.4 Lock File Guard

A lock file (`deye_refresh.lock`) in the `deye-cloud/` directory prevents concurrent executions of the script, whether invoked directly (cron, manual) or via the backend API (`POST /api/refresh`). Lock management is **exclusively** handled by the Python script — the backend does not participate in lock file operations.

**Lock file format** (JSON):

```json
{
  "pid": 12345,
  "started_at": "2026-01-15T10:30:00"
}
```

**Behavior:**

| Scenario | Action |
| --- | --- |
| Lock file absent | Create lock file, proceed |
| Lock file present, PID alive | Print error, exit 1 |
| Lock file present, PID dead | Log warning, remove stale lock, proceed |
| `--force` flag | Remove lock file (regardless of PID), log warning, proceed |

**Cleanup:** The lock file is deleted on normal exit, error exit, and signal handlers (SIGTERM, SIGINT).

### 7.5 Spurious Data Detection

```bash
python deye-logger.py --find-spurious
```

Two detection rules:

1. **Zero-reset**: `cumulative_consumption` is 0 but the previous row had a non-zero value.
2. **Incomplete data**: `complete='N'` (API returned fewer than 45 fields).

Consecutive spurious rows are grouped. Results stored in `spurious_records`.

```bash
python deye-logger.py --delete-spurious
```

Deletes all entries from `inverter_telemetry` where `device_timestamp` exists in `spurious_records`, then clears the tracking table.

### 7.6 Incomplete Data Completion (`-ci` / `--complete-incomplete`)

Incomplete records — `complete='N'`, i.e. fewer than 45 fields returned — are
never repaired by the automatic gap scanner, because gap detection keys off
missing *timestamps*: a row that exists but has NULL fields opens no gap. A
common cause is a single failed history-API batch call while backfilling a
day (§4.2): the day is then stored with exactly 5 NULL columns and every row
marked `complete='N'`, while the day still contains no timestamp gaps. Before
this pass, the only way to handle such rows was to delete them (§7.5). The
completion pass instead recovers the missing fields from the DeyeCloud
history API (#104).

```bash
python deye-logger.py --complete-incomplete
```

The pass works as follows:

1. Select all rows with `complete IS NULL OR complete='N'` and group them by
   day.
2. For each affected day, re-query the history API day-by-day via the
   existing `fetch_historical_range()` / `parse_history_response()` path.
3. **Fill-only merge** into the existing rows:
   - Only NULL columns are filled (`COALESCE`) — existing values are **never**
     overwritten.
   - `complete` is recomputed to `'Y'` once all 45 `EXPECTED_FIELDS` are
     present (this also self-heals stale `'N'` flags on already-complete rows).
   - `fetch_timestamp` is updated for rows that became complete.
   - Rows for which the API has no data are left untouched and reported.
4. Report: rows examined, rows completed, rows still incomplete.

The pass is idempotent: with no incomplete rows it performs no API calls. It
does not consult or write `gap_attempts` (that table tracks time gaps only),
and rows the API cannot complete remain available for the
`--find-spurious` / `--delete-spurious` workflow (§7.5).

## 8. Command-Line Interface

```
usage: deye-logger.py [-h] [--fetch-since FETCH_SINCE] [-g GAP]
                      [-u] [-ci] [-fs] [-ds] [-m] [--force] [-db DB]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--fetch-since` | str | — | Bulk import from date (7-day chunking) |
| `-g, --gap` | int | `3` | Min gap minutes to trigger backfill |
| `-m, --meta` | flag | — | Metadata check only: compare measure-points catalog vs `column_metadata`, report differences/new columns/versions; no writes, no data fetch (§7.2) |
| `-u, --update` | flag | — | Metadata update: same check as `-m`, then upsert `column_metadata`; no data fetch (§7.2) |
| `-ci, --complete-incomplete` | flag | — | Re-fetch days with incomplete records (`complete='N'`) and fill their NULL fields from the history API (fill-only merge, §7.6) |
| `-fs, --find-spurious` | flag | — | Detect spurious records |
| `-ds, --delete-spurious` | flag | — | Delete spurious records |
| `--force` | flag | — | Override lock file (clear stale/active lock) |
| `-db` | str | script dir | Path to SQLite database |

**Date formats supported** for `--fetch-since`:

- `YYYY-MM-DD`
- `DD Mon YYYY` / `DD MMMM YYYY`
- `YYYY/MM/DD`
- `DD-MM-YYYY`
- `MM/DD/YYYY`

## 9. Column Metadata Management

The deye-logger script fetches column metadata from the DeyeCloud API and stores it in the `column_metadata` table.

### 9.1 Metadata Fetch

The script calls the DeyeCloud API's measure points endpoint to retrieve the full list of available telemetry columns:

```
GET /v1.0/device/measurePoints
Authorization: Bearer {accessToken}
```

The response contains field codes and names for all available measure points. The script maps these to database columns using the field mapping information and stores the result in `column_metadata`.

### 9.2 Initialization

If the `column_metadata` table does not exist, the script creates it automatically (using `CREATE TABLE IF NOT EXISTS`).

### 9.3 Metadata Check / Update

Column metadata is **not updated on every refresh**. It is checked/updated only
by the **metadata maintenance pass** (§7.2):

```bash
python deye-logger.py -m        # check only — no writes, no data fetch
python deye-logger.py -u        # check + upsert column_metadata, no data fetch
```

`-m` and `-u` perform the same comparison (measure-points catalog vs stored
`column_metadata`): they report differences (new entries, renamed/alias
changes, unmapped entries), new/unknown API columns, and version identifiers
(from `telemetry_text`, §6.4). `-m` writes nothing and, when differences exist,
prompts the user to run `-u`; `-u` upserts known columns (INSERT OR REPLACE) so
previously-known columns are preserved even if the API returns fewer fields.
Neither flag fetches measurements or scans/backfills gaps.

**Alias rule** (§5.8, #105): when several API codes map to the same DB column
(a rename), `column_metadata` stores the code the API **currently returns** —
when several aliases are returned, the latest one in map order (the most recent
naming) wins; if none of the aliases are returned, the first one in map order
(the original name) is kept.

**Drives history requests** (§4.2, 3.3): the stored `api_field_code` is the
name `build_history_batches()` requests from the history API for that column
(fallback: newest alias in `HISTORY_FIELD_MAP` when no metadata row exists).
So `-u` (applying the alias) is the operational switch that redirects history
requests after a rename; `-m` reveals whether such an update is needed.

**Unmapped catalog entries** (3.3): entries returned by the measure-points
catalog that map to no known column (e.g. `MAIN`, `HMI`, or a freshly renamed
point) are reported, making renames discoverable.

### 9.4 Field Mapping

The script uses `FIELD_MAP` (DB column → API key names) and `HISTORY_FIELD_MAP` (API key → DB column) to map DeyeCloud API field codes to internal database column names. These mappings are used for:

1. **Data ingestion**: Translating API responses into the correct DB columns.
2. **Metadata population**: Determining the `column_name` for each `api_field_code` returned by the measure points API.

## 10. Schema Evolution

The script handles migration automatically in `init_database()`:

- **Column additions**: `ALTER TABLE ... ADD COLUMN` with `sqlite3.OperationalError` suppression.
- **Column type conversion**: `complete` column migration from REAL to TEXT (CREATE NEW → INSERT → DROP → RENAME).
- **Table reordering**: `telemetry_sorted` migration for timestamp-ordered data.
- **Stale data cleanup**: `gap_attempts_cleared` and `spurious_records_cleared` one-time migrations.
- **Table replacement**: `telemetry_text` one-time migration — drops the old `telemetry_raw` table (its data duplicated `inverter_telemetry` and was disposable) and creates `telemetry_text` (#93).

## 11. Dependencies

- Python 3.8+
- `requests`
- `python-dotenv`

## 12. Testing

### 12.1 Lock File Guard Tests

Tests are located in `deye-cloud/test/test_lock_guard.sh`. Run with:

```bash
bash deye-cloud/test/test_lock_guard.sh
```

| Test | Description | Expected |
| --- | --- | --- |
| 1 | Lock acquisition on fresh start | Lock file created with valid JSON (`pid`, `started_at`) |
| 2 | Concurrent execution rejection | Second invocation exits 1 with error message |
| 3 | Stale lock detection | Dead PID detected, lock cleaned, proceeds |
| 4 | `--force` flag override | Lock file removed regardless of PID state |
| 5 | Signal cleanup (SIGTERM) | Lock file removed when process receives SIGTERM |
| 6 | Corrupt lock file handling | Invalid JSON detected, lock cleaned, proceeds |

### 12.2 Test Script Structure

The test script (`test_lock_guard.sh`) uses temporary Python helper scripts that import the lock management functions from `deye-logger.py` without executing the full data ingestion pipeline. Each test:

1. Sets up the scenario (creates/destroys lock file as needed)
2. Runs the test invocation
3. Verifies the expected outcome
4. Reports pass/fail
5. Cleans up temporary files

**Note:** Test 7 (Backend lock file format) was removed — the backend no longer participates in lock file management.

### 12.3 Robustness & Raw-Capture Tests

Tests are located in `deye-cloud/test/test_data_capture.py`. Run with:

```bash
python3 deye-cloud/test/test_data_capture.py
```

The suite loads the ingestion functions from `deye-logger.py` (without running
the pipeline) and verifies, against a temporary in-memory database, that:

| Test | Description | Expected |
| --- | --- | --- |
| 1 | `_to_number()` conversion | numeric strings/ints → float; non-numeric (`9028-1727`), empty and `None` → `None`; never raises |
| 2 | `parse_device_data()` with non-numeric fields | a realtime `dataList` containing `MAIN`/`HMI` parses without error; known numeric columns are correct; non-numeric values are preserved in the record's raw capture |
| 3 | `parse_history_response()` with non-numeric fields | a history response containing `MAIN`/`HMI` parses without error and drops unmapped fields |
| 4 | `save_records()` text capture | saving a record writes the known columns to `inverter_telemetry` and stores **only non-numeric** fields (e.g. `MAIN`/`HMI`) into `telemetry_text`; re-saving an unchanged value updates nothing, a changed value replaces the row |

These tests are self-contained (dummy credentials, temp database) and do not
read or write the real `.env` or production database.

### 12.4 Incomplete Data Completion Tests

Tests are located in `deye-cloud/test/test_complete_incomplete.py`. Run with:

```bash
python3 deye-cloud/test/test_complete_incomplete.py
```

The suite loads the ingestion functions from `deye-logger.py` (without running
the pipeline), uses a temporary database and a mocked history fetch, and
verifies the fill-only completion semantics (§7.6, #104):

| Test | Description | Expected |
| --- | --- | --- |
| 1 | Fill NULL fields from mocked history | a 40/45 row is completed; existing values unchanged; `complete='Y'`; `fetch_timestamp` updated; an existing `complete='Y'` row on the same day is never touched |
| 2 | API data still missing a field | row stays `complete='N'`, existing values intact, row reported as remaining |
| 3 | History API returns no data | row left intact (`complete='N'`), existing values unchanged |
| 4 | Idempotency | after repair, a second run reports 0 incomplete rows and performs no history fetch |
| 5 | No incomplete rows | early exit, no history fetch |

### 12.5 Measure-Point Rename / Alias Tests

Tests are located in `deye-cloud/test/test_field_aliases.py`. Run with:

```bash
python3 deye-cloud/test/test_field_aliases.py
```

Self-contained (dummy credentials, temp database, no network). Verifies the
rename handling of §5.8/§6.1/§9.3 (#105):

| Test | Description | Expected |
| --- | --- | --- |
| 1 | `parse_history_response()` alias mapping | both `TotalGeneratorProduction` and `TotalProductionGenerator` map to `total_generator_production` |
| 2 | `parse_device_data()` alias chain | the old name wins when both are returned; the new name is used when only it is returned |
| 3 | `populate_column_metadata()` alias selection | stored `api_field_code` is the alias the API currently returns; first-in-map fallback when none are returned |
| 4 | `save_records()` completeness via alias | a 45-field record captured through the new name is stored `complete='Y'` |
| 5 | `build_history_batches()` name resolution | fallback requests the newest alias per column (9×5, no duplicates, within the 5-point limit); a stored `column_metadata.api_field_code` wins over the alias fallback (§4.2) |
| 6 | Invalid measure point warning | a batch rejected with `code 2104007` prints the one-shot actionable hint (add alias → `-m` → `-ci`) and is not re-printed for repeat occurrences in the same run; other codes keep the generic error (§5.9) |
| 7 | Unmapped catalog entries report | `-m` on a catalog containing an unknown name reports it; known names are not reported (§9.3) |

### 12.6 Metadata-only `-m`/`-u` Tests

Tests are located in `deye-cloud/test/test_meta_modes.py`. Run with:

```bash
python3 deye-cloud/test/test_meta_modes.py
```

Self-contained (dummy credentials, temp database, no network). Verifies the
rationalized metadata-only semantics of §7.2 (#106):

| Test | Description | Expected |
| --- | --- | --- |
| 1 | `-m` with no differences | reports "no metadata changes", no `-u` prompt, versions reported from `telemetry_text`, DB unchanged, no latest/history/gap calls |
| 2 | `-m` with differences | differences + new/unknown columns + versions reported, `-u` prompt shown, DB unchanged, no latest/history/gap calls |
| 3 | `-u` with differences | `column_metadata` updated (alias rule §9.3), update reported, no `-u` prompt, no latest/history/gap calls |
| 4 | Versions fallback | "no data captured yet" when `telemetry_text` has no version keys |
| 5 | `compare_column_metadata()` in sync | returns empty diff list |

## 13. Change Management

This section tracks changes to the design document itself. Every modification to this document must be recorded below.

| Version | Date | Section Changed | Description |
|---------|------|----------------|-------------|
| 1.0.0 | 2025-07-28 | All sections | Initial design document — API integration, data model, operational modes |
| 1.1.0 | 2026-07-30 | §6.3, §8, §9 | Column metadata no longer hardcoded — new `column_metadata` table populated from DeyeCloud API; deye-logger fetches measure points on each run; metadata serves as source of truth for backend `/api/columns` |
| 1.2.0 | 2026-07-30 | §8, §9 | Metadata update is opt-in via `-m/--meta` flag — no longer fetched on every run, reducing unnecessary API calls |
| 1.3.0 | 2026-07-30 | §7, §8 | Lock-file guard — `deye_refresh.lock` prevents concurrent executions; `--force` flag overrides stale/active locks; cleanup on exit and signals |
| 1.4 | 2026-07-30 | §3.1, §7.1, §7.2–§7.4, §12 | Design doc corrections: version format (major.minor only), §7.1 step numbering, §7.2–§7.4 section numbering, §3.1 add DEYE_SCRIPT_DIR env var, §12 test count to 7 scenarios |
| 1.5 | 2026-08-15 | §7.3, §12 | Remove backend lock file guard — lock management delegated entirely to Python script; removed Test 7 (Backend lock file format) from test table; clarified that backend does not participate in lock operations |
| 2.0 | 2026-09-17 | §2, §5.7, §6.1, §6.3, §6.4, §7.1, §7.2, §8, §9 | New features: (1) full raw data capture — new `telemetry_raw` table mirrors every API field (incl. non-numeric `MAIN`/`HMI` firmware strings and unknown fields); best-effort numeric conversion via `_to_number()`; ingestion no longer assumes all values are numeric; document the API's non-fixed superset of fields (§5.7); clearer error logging names the failing stage/endpoint (#91). (2) refresh/update split — the default run is a fast data-only **refresh** (no metadata); new `-u/--update` maintenance pass refreshes column metadata, detects new columns, and reports API/firmware version (§7.2) (#92) |
| 2.2 | 2026-09-17 | §2, §5.7, §6.3, §6.4, §7.1, §7.2, §10, §12 | `telemetry_raw` → `telemetry_text` (#93): only **non-numeric** values are stored (numeric data is no longer duplicated from `inverter_telemetry`); one row per `api_key`, updated only when the value changes; one-time `telemetry_text` migration drops the old `telemetry_raw` data |
| 2.1 | 2026-09-17 | §1 | Overview now lists all command-line arguments accepted by `deye-logger.py` (full reference remains §8) |
| 3.0 | 2026-12-01 | §1, §7.6, §8, §12.4 | New feature: incomplete data completion — new `-ci/--complete-incomplete` pass re-fetches days containing `complete='N'` records and fills their NULL fields via fill-only merge (`COALESCE`, existing values never overwritten), recomputing `complete` and `fetch_timestamp`; idempotent, no `gap_attempts` interaction; leftover rows remain eligible for §7.5 deletion (#104) |
| 3.1 | 2026-12-01 | §5.8, §6.1, §9.3, §12.5 | Deye rename `TotalGeneratorProduction` → `TotalProductionGenerator` (effective 2026-10-25, silently omitted from responses) — document the rename quirk; both names map to `total_generator_production` (realtime alias chain, history dual mapping); `column_metadata` stores the alias the API currently returns (#105) |
| 3.2 | 2026-12-01 | §4.2, §5.8, §12.5 | Fix: history request batches now send the new name `TotalProductionGenerator` (batch 9) and keep the legacy name in its own batch 10 for pre-rename backfill — the 3.1 request batch still sent only the old name, which the API silently omits, leaving all records since 2026-10-25 stuck at `complete='N'` (#105) |
| 3.3 | 2026-12-01 | §4.2, §5.5, §5.8, §5.9, §9.3, §12.5 | Future-proofing for measure-point renames (#105 follow-up): history requests are built by `build_history_batches()` from `column_metadata.api_field_code` (newest-alias fallback) instead of hard-coded names — a future rename is fixed by adding the alias to the map + one `-m` run, no batching edits; legacy batch dropped (the API now rejects the old name with `2104007` for **all** dates, including pre-rename; the new name serves all history — verified 2026-12-01); new §5.9 documents the explicit rejection; a `2104007` batch response prints a one-shot actionable hint (add alias → `-m` → `-ci`) instead of a repeated generic error; `-m`/`-u` reports catalog entries that map to no known column, making renames discoverable |
| 3.4 | 2026-12-01 | §1, §2.2, §7.1, §7.2, §8, §9.3, §12.6 | Rationalize `-m`/`-u` as metadata-only (#106): both fetch measure-points catalog, compare vs `column_metadata`, report diffs/new columns/versions; `-m` is check-only (no writes, prompts to run `-u` on differences), `-u` upserts `column_metadata`; **neither fetches measurements or scans/backfills gaps**. Version report reads `MAIN`/`HMI`/`ProtocolVersion` from `telemetry_text` (no data fetch) with "no data captured yet" fallback. Default refresh unchanged (data-only). |
