# DeyeCloud Solar Data Logger

Fetches telemetry data from [DeyeCloud](https://deyecloud.com) and stores it in a local SQLite database. Supports realtime data capture, automatic gap detection/backfill, bulk historical data import, and a browser-based viewer.

For detailed design, architecture, data model, and API documentation, see:

- **[deye-cloud-design.md](deye-cloud/deye-cloud-design.md)** — Python logger script (data fetching, gap backfill, spurious data)
- **[frontend-design.md](frontend/frontend-design.md)** — Browser viewer (SPA, Chart.js, AG Grid)
- **[backend-design.md](backend/backend-design.md)** — HTTP server (Deno + Express, REST API)

## Features

- Realtime telemetry polling (45 fields: PV strings 1–3, battery, grid, load, consumption, temperatures, generator)
- Automatic gap detection — backfills data breaks from the history API (configurable via `GAP_THRESHOLD_MINUTES`)
- Spurious data detection & cleanup — removes corrupted API records (zero-reset or incomplete responses)
- Incomplete data completion — `--complete-incomplete` re-fetches days with `complete='N'` records and fills their NULL fields (fill-only merge)
- Bulk historical import via `--fetch-since` (7-day chunking to respect API limits)
- SQLite storage with indexed timestamps

## Snapshots

[Deye logger charts snapshots](Screenshots/):

- [Snapshot 1](Screenshots/Screenshot%202026-11-04%20145533.png)
- [Snapshot 2](Screenshots/Screenshot%202026-11-04%20145623.png)
- [Snapshot 3](Screenshots/Screenshot%202026-11-04%20145656.png)
- [Snapshot 4](Screenshots/Screenshot%202026-11-04%20145718.png)
- [Snapshot 5](Screenshots/Screenshot%202026-11-04%20145801.png)

## Project Structure

```
deye-logger/
├── deye-cloud/            # Python data-fetching script
│   ├── deye-logger.py     # Main logger script
│   ├── deye-cloud-design.md  # Design document (architecture, API, data model)
│   ├── .env               # Credentials (git-ignored)
│   └── .env.example       # Template
├── backend/               # Deno + Express HTTP server — see [backend-design.md](backend/backend-design.md)
│   ├── main.ts            # Server entry point
│   ├── start.sh           # Build + serve script
│   └── deno.json          # Deno configuration
├── frontend/              # Browser viewer — see [frontend-design.md](frontend/frontend-design.md)
│   ├── src/               # TypeScript source
│   ├── public/            # Static files
│   └── package.json       # Node dependencies
├── .gitignore
├── deye_solar_data.db     # SQLite database (git-ignored)
└── README.md
```

## Requirements

- **Python 3.8+** (logger)
- [Deno](https://deno.com/) 2.x+ (viewer)
- Node.js 18+ with npm (viewer build tooling)

### Installing Prerequisites

**Python packages:**
```bash
pip install requests python-dotenv
```

**Deno (viewer only):**
```bash
# Linux / macOS — package manager preferred
sudo apt install deno          # Debian/Ubuntu
brew install deno              # macOS
# or: curl -fsSL https://deno.land/install.sh | sh

# Windows: winget install DenoLand.Deno
```

**Node.js (viewer only):**
```bash
# Debian/Ubuntu:
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs
# Fedora/RHEL/Rocky/Alma:
sudo dnf install -y nodejs
# macOS:
brew install node
# Windows:
winget install OpenJS.NodeJS.LTS
```

**Project dependencies (viewer only):**
```bash
cd frontend && npm install && cd ..
```

## Setup

1. **Create the environment file:**
   ```bash
   cp deye-cloud/.env.example deye-cloud/.env
   ```

2. **Edit `deye-cloud/.env`** with your DeyeCloud credentials:

   | Variable | Description |
   |---|---|
   | `DEYE_APP_ID` | Your DeyeCloud developer appId |
   | `DEYE_APP_SECRET` | Your DeyeCloud developer appSecret |
   | `DEYE_EMAIL` | DeyeCloud account email |
   | `DEYE_PASSWORD` | **SHA-256 hash** of your DeyeCloud password |
   | `DEYE_INVERTER_SN` | Your inverter serial number |
   | `DEYE_BASE_URL` | API base URL (defaults to `https://eu1-developer.deyecloud.com`) |
   | `DB_NAME` | Path to SQLite database (relative to script dir; default `deye_solar_data.db` in the same dir as the script) |

   Compute the password hash:
   ```bash
   echo -n "yourpassword" | sha256sum
   ```

## Usage

### Normal operation (fetch latest + backfill gaps)

```bash
cd deye-cloud
python deye-logger.py
```

Fetches latest telemetry, saves to database, and scans for gaps >3 minutes — auto-backfilling from the history API.

```bash
python deye-logger.py --gap 5   # only backfill gaps >5 min
python deye-logger.py -db /custom/path/my_solar_data.db  # custom DB
```

### Bulk historical import

```bash
python deye-logger.py --fetch-since "1 July 2026"
```

Supports formats: `YYYY-MM-DD` (optionally with time, e.g. `YYYY-MM-DD HH:MM`), `DD Mon YYYY`, `DD MMMM YYYY`, `YYYY/MM/DD`, `DD-MM-YYYY`, `MM/DD/YYYY`.

### Spurious data management

```bash
python deye-logger.py --find-spurious   # detect corrupted records
python deye-logger.py --delete-spurious # remove them
```

Short flags `-fs` and `-ds` also available.

### Completing incomplete data

```bash
python deye-logger.py --complete-incomplete   # short flag: -ci
```

Records the API returned with fewer than 45 fields are stored as `complete='N'` with
NULL columns (e.g. one failed history-API batch call leaves a whole day with 5 missing
fields). The gap scanner never revisits such days because the timestamps exist — this
pass re-fetches the affected days and fills the NULL fields **without overwriting
existing values**. Rows the API cannot complete are left in place for the spurious-data
workflow above.

### Metadata check / update

```bash
python deye-logger.py -m   # check only: report differences, no writes, no data fetch
python deye-logger.py -u   # same check, then apply updates to column_metadata
```

`-m`/`-u` are metadata-only: they fetch the measure-points catalog, compare it
against `column_metadata`, report new/unknown columns and version identifiers
(from `telemetry_text`), and do **not** fetch measurements or scan/backfill
gaps. `-m` writes nothing and prompts to run `-u` when differences exist; `-u`
upserts `column_metadata`.

## Browser Viewer

A lightweight web viewer ([Chart.js](https://www.chartjs.org/) + [AG Grid](https://www.aggrid.com)) for browsing the SQLite database via a [Deno](https://deno.com/) + [Express](https://expressjs.com/) server using Node's native `node:sqlite` module.

### Starting the Viewer

```bash
bash backend/start.sh
```

Opens `http://localhost:8090` with today's data loaded. Development mode with auto-rebuild:

```bash
cd frontend && npm run dev
```

### Running as a Service with pm2 (production)

In production (e.g. fedora-nuc) deye-logger runs under [pm2](https://pm2.keymetrics.io/),
supervising `backend/start.sh` — which bundles the frontend (esbuild) and then
runs the Deno server. See `ecosystem.config.cjs` in the project root. The
Python fetcher (`deye-cloud/deye-logger.py`) is a one-shot cron job and is
**not** part of pm2 (see "Scheduled Runs" below).

**First deployment (migrating away from a manually run `start.sh`):** stop any
running `start.sh` first (Ctrl+C in its terminal — otherwise port 8090 stays
taken), then:

```bash
cd ~/Workspace/deye-logger        # this repo, on the master branch
pm2 delete deye-logger 2>/dev/null  # remove any old process of this name
pm2 start ecosystem.config.cjs
pm2 save                    # restore this process list on reboot
pm2 startup                 # enable boot-on-reboot (run the command it prints)
```

Day-to-day management:

```bash
pm2 status                  # uptime, restarts, memory
pm2 logs deye-logger        # tail stdout/stderr
pm2 restart deye-logger     # after a deploy (git pull; also rebuilds frontend)
pm2 stop deye-logger
pm2 monit                   # live CPU/memory monitor
```

Day-to-day deploys (after merging to `master` and pulling on the server):

```bash
cd ~/Workspace/deye-logger && git pull
pm2 restart deye-logger     # start.sh re-bundles the frontend on each start
```

> **Keep `watch: false` in `ecosystem.config.cjs`.** because `start.sh` rebuilds
> `frontend/public/app.js` on every start; with pm2 watch enabled, that file
> change triggers a restart, which rebuilds again — an infinite restart loop
> that takes the server down for a few seconds every minute.

### Viewer Features

The viewer supports three major views — **Series**, **Histogram**, **Stats** — each with a
grid variant, plus a transient **Select** panel for column selection. Toggle between major
views via the **Series** / **Histogram** / **Stats** buttons (grid variants via the **Grid**
button):

- **Series** — time-series line chart with multiple y-axes (one per unit)
- **Data Grid** — sortable, filterable, resizable AG Grid with units in column headers and CSV export
- **Histogram** — one time-binned bar chart per selected column (5/10/15/30/60 min bins) showing averages across a date range
- **Histogram Grid** — binned data as a sortable AG Grid (with CSV export)
- **Stats** — per-column stat cards (average, max, min, high/low thresholds, avg time above/below threshold) with tooltips
- **Stats Grid** — the same statistics as a table (rows = measurements, columns = statistics)

Controls in the toolbar:
- **Bin size** — choose bin width (5/10/15/30/60 minutes); visible in histogram modes
- **Day filter** — filter by day of week (All/Sun/Mon/Tue/Wed/Thu/Fri/Sat); visible in histogram and stats views
- **High/Low cutoff** — set the percentile used for the high/low thresholds (default 95%/5%); visible in the stats view

Additional features:
- **Date navigation** — ‹/› arrows, a Today button, and From/To date inputs with range selection
- **Column selection** — toggle columns on/off via the Select panel (transient), persisted in localStorage ("Save as Default")
- **Summary cards** — per-column Max/Latest value cards with units (e.g. `1245.6 W`, `85 %`), persisted in localStorage (Latest available when today is selected)
- **Version badge** — shows frontend and backend versions
- **Refresh button** — triggers a background `deye-logger.py` run to fetch latest telemetry, then reloads the view
- **URL-stateful** — all data views are bookmarkable via URL parameters (`view`, `date`, `from`, `to`, `binSize`, `dayFilter`, `highCutoff`, `lowCutoff`)

### Server Options

| Flag | Description | Example |
|---|---|---|
| `-H, --host` | Bind host | `bash backend/start.sh -H 0.0.0.0` |
| `-p, --port` | Port (default: 8090) | `bash backend/start.sh -p 3000` |
| `-d, --db` | Database path | `bash backend/start.sh -d /custom/path.db` |

Bind to all interfaces for network access: `bash backend/start.sh -H 0.0.0.0`

Or start directly with Deno (skips build step):
```bash
cd backend
deno run -A main.ts --host 0.0.0.0 --port 8090 --db=../deye_solar_data.db
```

### Development Tasks

The backend uses Deno tasks for common development workflows. Run from the `backend/` directory:

| Task | Command | Description |
|------|---------|-------------|
| `lint` | `deno task lint` | Run Deno linter |
| `fmt` | `deno task fmt` | Format code with Deno formatter |
| `dev` | `deno task dev` | Start the server (same as `deno run -A main.ts`) |
| `build` | `deno task build` | Bundle the frontend with esbuild |

Example:
```bash
cd backend
deno task lint   # lint TypeScript files
deno task fmt    # format TypeScript files
```

> **Note:** `start.sh` uses `lsof` to detect and kill any existing instance on the specified port. If `lsof` is unavailable, use `fuser -k <port>/tcp` instead.

## Scheduled Runs

Use cron for periodic telemetry fetches (e.g., every 5 minutes):

```bash
crontab -e
# Add:
*/5 * * * * /usr/bin/python3 /home/<user>/Workspace/deye-logger/deye-cloud/deye-logger.py >> /home/<user>/Workspace/deye-logger/cron.log 2>&1
```
