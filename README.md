<p align="center">
  <img src="assets/icon.svg" alt="PeakPulse icon" width="96" height="96" />
</p>

<h1 align="center">PeakPulse</h1>

**PeakPulse** — a fast, local-first, Linux-native **Strava analytics dashboard and incremental sync application**, built in **Python** (**SQLite + ZSTD Parquet + FastAPI + pywebview**) to own, explore, and visualize your full training history offline.

<p align="center">
  <img src="assets/screenshots/overview.png" alt="PeakPulse Overview dashboard on Linux" width="760" />
</p>

<details>
<summary><strong>More Screenshots (Monthly, Places &amp; Heatmap, Activity Telemetry)</strong></summary>
<br />
<p align="center">
  <img src="assets/screenshots/app.png" alt="PeakPulse Monthly dashboard" width="760" />
</p>
<p align="center">
  <img src="assets/screenshots/places.png" alt="PeakPulse Places and GPS Heatmap" width="760" />
</p>
<p align="center">
  <img src="assets/screenshots/activity.png" alt="PeakPulse Activity detail with GPS route and per-second telemetry" width="760" />
</p>
</details>

## Inspiration & Credits

PeakPulse was built to keep a complete, queryable local archive of personal endurance training data — from high-level yearly volume down to per-second GPS, heart rate, cadence, altitude, and power streams — with automatic delta synchronization and a clean native Linux desktop UI.

PeakPulse is an **independent open-source project** and is not affiliated with, endorsed by, or sponsored by Strava, Inc.

This project was generated using the **[Antigravity](https://antigravity.google/)** AI development tool.

## Features

- **Monthly dashboard (default landing view)** — focused view of the current month with dynamic sport filter (showing only sports performed in that month), **Compare** mode defaulting to *Previous Month* (also *Off*, *Same Month Last Year*, or *Both*), cumulative distance curve, daily volume, session speed/HR trends, **Heart Rate Zones (Z1–Z5) & Polarization** computed locally from per-second Parquet streams, and clickable session list
- **Overview dashboard** — multi-year KPIs, yearly progression, monthly distance & elevation volume, GitHub-style daily activity calendar heatmap, **Annual Relative Effort** (Strava `suffer_score` with local TRIMP fallback and 3-month rolling trend), and **Sport Distribution**
- **Places & Heatmap** — interactive GPS heatmap and route explorer powered by Leaflet + `leaflet.heat` with **Clean Light**, **Dark Matter**, **Satellite**, and **Topographic** basemaps, multi-color heatmaps, routes, pins, and inline legend (*Fire Glow*, *By Sport*, *By Year*), automatic 5 km locality clustering, cached OpenStreetMap Nominatim place names, and *Home Base* / *Fit All* navigation
- **Activities explorer & per-second telemetry** — search by activity title or starting city, filter by **Races Only** (from Strava `workout_type` tags), narrow by distance with an adaptive **dual-handle distance range slider (`min–max km`)**, click any column header to sort, and inspect any activity with an interactive GPS route map, zoomable multi-channel ECharts telemetry (heart rate, speed, altitude), and Laps / Metric Splits tables
- **Records & Personal Bests** — sport-specific personal records (defaulting to your most practiced sport) across *All Years* or any individual year, featuring clickable session/volume/streak record cards (*Longest Distance*, *Longest Duration*, *Biggest Climb*, *Fastest Session*, *Highest Effort/Power*, *Best Month*, *Best Week*, *Longest Streak*) and a **Best Efforts** table (`400m` to `Marathon` / `50K`) with year-vs-PR comparison and expandable **Top 3 podiums**
- **AI Coach Insights (optional, manual trigger)** — multi-provider cloud coaching (**Google Gemini**, **OpenAI**, **Anthropic Claude**) via `httpx` with live model discovery (`ListModels`), instant zero-token local KPI snapshots (`7d / 30d / 365d`), structured coaching cards (verdict, 7-day review using laps, metric splits pacing/cardiac drift & Strava notes, 30d/365d trends, strengths, watch-outs, and actionable next steps), per-sport saved athlete goals, Italian/English coach output, and persistent SQLite report history with real token counters and stale-data badges
- **Sync & API Control Panel** — live progress bar, real-time Server-Sent Events (SSE) log console, Strava 15-minute and daily API quota gauges, OAuth connection status, local archive coverage & disk usage, and toggleable **Auto-sync delta on app launch**
- **Resumable incremental delta sync** — fetches only new activities after the latest saved activity (with a 7-day overlap window to catch recent edits without duplicates), automatically waits for 15-minute rate-limit resets, and pauses cleanly before the daily quota so multi-year backfills resume seamlessly
- **Hybrid SQLite + Parquet storage** — relational metadata, laps, metric splits, gear, place-name cache, and saved AI coach insights/goals in SQLite (`data/peakpulse.db`, WAL mode), paired with ZSTD-compressed per-second telemetry streams in Apache Parquet (`data/streams/<year>/<activity_id>.parquet`)
- **Native Linux desktop integration** — launches inside a native GTK/WebKit window via `pywebview` with Light / Dark theme toggle (defaulting to a minimal light theme) and a 1-command Freedesktop `.desktop` launcher (`peakpulse install-desktop`) for your application menu and dock
- **Security-first, local-only design** — local HTTP server binds exclusively to `127.0.0.1` with `TrustedHostMiddleware`, blocks cross-origin `POST`/`DELETE` requests (`403`), sets strict security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), validates a cryptographic OAuth2 `state` parameter against CSRF, writes tokens atomically with `0600` POSIX permissions (no TOCTOU window), keeps AI API keys strictly server-side in `.env`, parameterizes all SQL queries with allowlisted sort columns, and enforces Parquet path-traversal checks

## Modular Architecture

PeakPulse combines a modular Python sync/storage engine with an embedded FastAPI + ECharts + Leaflet frontend rendered in a native `pywebview` window:

- `src/peakpulse/cli.py` — Typer CLI entry point (`auth`, `sync`, `status`, `ui`, `install-desktop`)
- `src/peakpulse/config.py` — Environment loading (`.env`) and path resolution (`PEAKPULSE_DATA_DIR`, `PEAKPULSE_OAUTH_PORT`, optional AI provider keys)
- `src/peakpulse/auth.py` — Localhost OAuth2 flow with CSRF `state` verification, `0600` token persistence, and automatic token refresh
- `src/peakpulse/client.py` — Strava API v3 HTTP client (`httpx`) with dynamic `X-ReadRateLimit-*` header tracking and retry handling
- `src/peakpulse/storage.py` — SQLite WAL schema, idempotent upserts, ZSTD Parquet stream writer/reader, HR zone / Relative Effort / Personal Best / Insight analytics queries
- `src/peakpulse/coach.py` — Multi-provider AI Coach client (Gemini, OpenAI, Anthropic via `httpx`), live `ListModels` discovery, prompt builder, and structured JSON normalization
- `src/peakpulse/sync.py` — 3-phase resumable sync engine (summaries → details/laps/splits/gear → per-second Parquet streams)
- `src/peakpulse/sync_manager.py` — Thread-safe background sync controller with cooperative cancellation and live log ring buffer
- `src/peakpulse/desktop.py` — Native GTK/WebKit `pywebview` launcher (with browser fallback) and Freedesktop `.desktop` installer
- `src/peakpulse/web/app.py` — FastAPI REST endpoints (`/api/overview`, `/api/monthly`, `/api/map`, `/api/activities`, `/api/records`, `/api/insights/*`, `/api/status`, `/api/sync/*`) and SSE stream
- `src/peakpulse/web/static/` — Frontend UI (`index.html`, `styles.css`, `app.js`)
- `assets/` — Vector (`icon.svg`) and raster (`icon.png`) Papirus-style application icons
- `tests/` — Unit and API integration tests (`pytest`)

---

## 1. System Dependencies (Debian / Ubuntu)

Install Python `>= 3.11`, [`uv`](https://docs.astral.sh/uv/), and the native GTK/WebKit bindings once:

```bash
sudo apt update
sudo apt install -y \
  python3-gi \
  python3-gi-cairo \
  gir1.2-gtk-3.0 \
  gir1.2-webkit2-4.1
```

---

## 2. Initial Setup & Strava OAuth2

1. Create a personal API application on [Strava API Settings](https://www.strava.com/settings/api) and set **Authorization Callback Domain** to `localhost`.
2. Copy `.env.example` to `.env` and fill in your credentials:
   ```bash
   cp .env.example .env
   ```
   ```env
   STRAVA_CLIENT_ID=your_client_id_here
   STRAVA_CLIENT_SECRET=your_client_secret_here

   # Optional: enable AI Coach Insights (configure one or more)
   # GEMINI_API_KEY=your_gemini_api_key_here
   # OPENAI_API_KEY=your_openai_api_key_here
   # ANTHROPIC_API_KEY=your_anthropic_api_key_here
   ```
3. Install dependencies and authenticate once:
   ```bash
   uv sync
   uv run peakpulse auth
   ```
   Tokens are saved locally in `data/tokens.json` (`0600`) and refreshed automatically on future runs.

---

## 3. Run & Linux Desktop Launcher

```bash
uv run peakpulse install-desktop   # Installs ~/.local/share/applications/peakpulse.desktop
uv run peakpulse ui                # Launch PeakPulse in a native Linux window
uv run peakpulse ui --browser      # Optional: open in your default web browser
```

Once installed, search for **PeakPulse** in your Linux application menu and pin it to your dock.

---

## 4. CLI Commands & Local Data Layout

```bash
uv run peakpulse sync                 # Incremental delta sync (details + per-second streams)
uv run peakpulse sync --summary-only  # Fast sync of activity summaries only
uv run peakpulse sync --limit 5       # Sync details/streams for up to 5 activities
uv run peakpulse status               # Show archive coverage and disk usage
uv run pytest -v                      # Run unit & API test suite
```

All local data is stored under `data/` (configurable via `PEAKPULSE_DATA_DIR` in `.env`, gitignored by default):

- `data/peakpulse.db` — SQLite database (`activities`, `laps`, `splits_metric`, `gear`, `sync_state`, `place_cache`, `coach_insights`, `coach_goals`)
- `data/streams/<year>/<activity_id>.parquet` — ZSTD-compressed per-second telemetry streams
- `data/tokens.json` — Local Strava OAuth2 tokens (`0600`)

## License

MIT — see [LICENSE](LICENSE).
