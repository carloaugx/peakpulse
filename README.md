<p align="center">
  <img src="assets/icon.svg" alt="PeakPulse icon" width="96" height="96" />
</p>

<h1 align="center">PeakPulse</h1>

**PeakPulse** — a fast, local-first, Linux-native **endurance training, Garmin health &amp; AI coaching desktop application**, built in **Python** (**SQLite + ZSTD Parquet + FastAPI + pywebview**) to sync, explore, and own your **Strava** workouts, **Garmin Connect** daily recovery metrics, and **Cloud or 100% Local AI Coach** insights offline.

<p align="center">
  <img src="assets/screenshots/overview.png" alt="PeakPulse multi-year Overview dashboard" width="760" />
</p>
<p align="center">
  <img src="assets/screenshots/app.png" alt="PeakPulse Training dashboard on Linux" width="760" />
</p>
<p align="center">
  <img src="assets/screenshots/health.png" alt="PeakPulse Garmin Connect Health dashboard (VO2 Max, HRV, Sleep Stages, Body Battery, Stress &amp; Steps)" width="760" />
</p>
<p align="center">
  <img src="assets/screenshots/insights.png" alt="PeakPulse AI Coach Insights dashboard" width="760" />
</p>
<p align="center">
  <img src="assets/screenshots/places.png" alt="PeakPulse Places and GPS Heatmap" width="760" />
</p>
<p align="center">
  <img src="assets/screenshots/photos.png" alt="PeakPulse Google Photos-style Activity Photos gallery" width="760" />
</p>
<p align="center">
  <img src="assets/screenshots/activity.png" alt="PeakPulse Activity detail with GPS route and per-second telemetry" width="760" />
</p>

## Inspiration &amp; Credits

PeakPulse was built to keep a complete, queryable local archive of personal endurance performance and daily physiological recovery — combining multi-year **Strava** training volume and per-second GPS/HR/power telemetry with **Garmin Connect** daily health metrics (**VO2 Max, HRV, resting HR, sleep stages, Body Battery, stress, steps**) and an on-demand **AI Coach** that reasons across both your training load and recovery trends inside a clean native Linux desktop UI.

PeakPulse is an **independent open-source project** and is not affiliated with, endorsed by, or sponsored by Strava, Inc. or Garmin Ltd.

This project was generated using the **[Antigravity](https://antigravity.google/)** AI development tool.

## Features

- **Training dashboard (default landing view)** — focused monthly view with dynamic sport filter (showing only sports performed in that month), **Compare** mode defaulting to *Previous Month* (also *Off*, *Same Month Last Year*, or *Both*), cumulative distance curve, daily volume, session speed/HR trends, **Heart Rate Zones (Z1–Z5) &amp; Polarization** computed locally from per-second Parquet streams, and clickable session list
- **Overview dashboard** — multi-year KPIs, yearly progression, monthly distance &amp; elevation volume, GitHub-style daily activity calendar heatmap, **Annual Relative Effort** (Strava `suffer_score` with local TRIMP fallback and 3-month rolling trend), and **Sport Distribution**
- **Garmin Connect Health dashboard (optional, auto-enabled)** — connects directly to the official free **Garmin Connect Personal API** (no third-party bridges or unofficial scrapers) to sync and visualize daily **VO2 Max &amp; Intensity Minutes** (Running/Generic &amp; Cycling MaxMET paired with Vigorous &amp; Moderate aerobic minutes), **HRV (RMSSD + 7-day rolling average)**, **Resting Heart Rate**, **Sleep Stages (Deep, REM, Light) &amp; Sleep Score**, **Body Battery Peak &amp; Average Stress**, and **Daily Steps vs Garmin Step Goal**, with 7-day vs 30-day trend deltas and instant range switching (`30d` default, `90d`, `180d`, `365d`, `All Time`)
- **AI Coach Insights &amp; Interactive "Ask Coach" Chat (Cloud AI &amp; 100% Local AI, auto-enabled)** — supports both **Cloud AI** (**Google Gemini**, **OpenAI**, **Anthropic Claude**) and **Local AI** (**Ollama**, **LM Studio**, or any OpenAI-compatible server for 100% offline, zero-token coaching) with automatic model discovery (`ListModels`, `/api/tags`, `/v1/models`), grammar-constrained `json_schema` output, zero-token local KPI snapshots (`7d / 30d / 365d`), **automatic Garmin Health recovery enrichment**, structured coaching reports, per-sport saved athlete goals, Italian/English output, and persistent SQLite history — plus a contextual **Ask Coach** slide-over streaming chat drawer (SSE) available directly from **Training**, **Health**, and any **Activity detail** view (strictly capped at max 365 days, automatically cross-referencing training load with health/recovery state)
- **Places &amp; Heatmap** — interactive GPS heatmap and route explorer powered by Leaflet + `leaflet.heat` with **Clean Light**, **Dark Matter**, **Satellite**, and **Topographic** basemaps, multi-color heatmaps/routes/pins (*Fire Glow*, *By Sport*, *By Year*), automatic locality clustering &amp; cross-sport municipality merging via cached OpenStreetMap Nominatim reverse geocoding, expandable per-locality activity lists, and *Home Base* / *Fit All* navigation
- **Activities explorer &amp; per-second telemetry** — search by activity title or starting city, filter by **Races Only** (from Strava `workout_type` tags), narrow by distance with an adaptive **dual-handle distance range slider (`min–max km` / `mi`)**, sort by any column, and inspect any session with an interactive GPS route map, zoomable multi-channel ECharts telemetry (heart rate, speed, altitude), and Laps / Metric Splits tables
- **Activity Photos &amp; Google Photos-style gallery (optional, opt-in)** — enable **Activity Photos** in *Settings* to download Strava activity photos locally during sync (`data/photos/<year>/<activity_id>/`), browse them offline grouped by day and city with instant search, keep RAM usage low via cached `420px` JPEG thumbnails (`Pillow`), and open full-resolution images in a keyboard-navigable lightbox with one-click jump to the activity
- **Records &amp; Personal Bests** — sport-specific personal records across *All Years* or any individual year (*Longest Distance*, *Longest Duration*, *Biggest Climb*, *Fastest Session*, *Highest Effort/Power*, *Best Month*, *Best Week*, *Longest Streak*) plus a **Best Efforts** table (`400m` to `Marathon` / `50K`) with year-vs-PR deltas and expandable **Top 3 podiums**
- **Settings, encrypted Integrations &amp; smart sidebar** — collapsible **Integrations &amp; API Keys** cards for **Strava API** (with **in-app OAuth2** *Connect / Reconnect / Disconnect*), **Garmin Connect Health API** (with one-click **Test Connection**), **Cloud AI**, and **Local AI** (with **Test &amp; Discover Models** and configurable timeouts) — encrypted at rest with **AES-256-GCM** via your Linux **OS Keyring (`libsecret`)** with live status updates and automatic sidebar gating (**Health** and **Insights** tabs appear automatically only when their respective integrations are connected) — alongside **Color scheme** (*Auto* GNOME/GTK detection, *Light*, *Dark*), **Units** (*Metric* / *Imperial*), **Auto-sync on launch**, **Default sport**, **Coach Language** (*Italiano* / *English*), and **Activity Photos**
- **Offline Strava Bulk Export (.zip) import (no subscription required)** — import your entire Strava archive (`activities.csv` in English or Italian, `.fit`/`.fit.gz`, `.gpx`/`.gpx.gz`, `.tcx`/`.tcx.gz` telemetry streams, laps, computed 1 km metric splits, gear, GPS polylines, and `media/` photos) directly from **Sync &amp; API → Import Strava Export (.zip)** or via `peakpulse import-strava <export.zip>` — ideal both for bootstrapping years of history without API rate limits and for using PeakPulse completely offline without a paid Strava subscription
- **Sync &amp; API Control Panel &amp; automatic delta sync** — syncs new **Strava** activities (with a 7-day lookback for edits/photos and automatic 15-minute rate-limit handling) and **Garmin Connect Health** daily metrics automatically on startup or manually via live SSE progress and logs (`Sync Health Only` also available)
- **Hybrid SQLite + Parquet (+ optional Photos) local archive** — relational workout metadata, laps, metric splits, gear, daily Garmin health records (`wellness_daily`), photo metadata, place cache, settings, and AI coach reports in SQLite (`peakpulse.db`, WAL mode), paired with ZSTD-compressed per-second telemetry streams in Apache Parquet (`streams/<year>/<activity_id>.parquet`)
- **Self-contained Flatpak &amp; native Linux desktop integration** — packaged as a self-contained **Flatpak** (`io.github.carloaugx.PeakPulse`) on `org.gnome.Platform` with offline-bundled frontend libraries (`ECharts`, `Leaflet`, `leaflet.heat`), XDG data/config paths, and native GTK/WebKit rendering (`pywebview`) with persistent window size &amp; maximized state across launches
- **Security-first, local-only design** — binds exclusively to `127.0.0.1` with `TrustedHostMiddleware`, blocks cross-origin state-changing requests (`403`), sets strict security headers, validates OAuth2 `state` against CSRF, encrypts API keys via `libsecret` + AES-256-GCM (`0600`, never echoed back to the UI), writes OAuth tokens atomically (`0600`), parameterizes all SQL queries, enforces HTTPS-only/anti-SSRF + 25 MB streaming caps on CDN photo downloads and Pillow decompression-bomb limits, escapes HTML attributes, and enforces path-traversal checks

## Modular Architecture

- `src/peakpulse/cli.py` — Typer CLI entry point (`auth`, `sync`, `status`, `ui`, `install-desktop`)
- `src/peakpulse/config.py` — XDG &amp; Flatpak-aware path resolution, `.env` fallback, and settings loading
- `src/peakpulse/secrets_store.py` — Encrypted API secrets store (OS Keyring `libsecret` + AES-256-GCM `secrets.enc` with atomic `0600` writes)
- `src/peakpulse/auth.py` — Localhost Strava OAuth2 flow with CSRF `state` verification, `0600` token persistence, and automatic token refresh
- `src/peakpulse/client.py` — Strava API v3 HTTP client (`httpx`) with dynamic `X-ReadRateLimit-*` tracking, retry handling, and HTTPS CDN photo downloader
- `src/peakpulse/garmin_client.py` — Official Garmin Connect Personal API HTTP client (`httpx`) with automatic 24h Bearer JWT exchange and daily health aggregation (VO2 Max, HRV, sleep stages &amp; score, resting HR, Body Battery, stress, steps &amp; step goal)
- `src/peakpulse/storage.py` — SQLite WAL schema &amp; migrations, idempotent upserts, ZSTD Parquet stream writer/reader, cached `Pillow` thumbnail generator, and Overview / Monthly / Places / Records / Health / Coach analytics queries
- `src/peakpulse/coach.py` — Multi-provider AI Coach client (Gemini, OpenAI, Anthropic, and Local AI via Ollama / LM Studio / OpenAI-compatible servers) with live model discovery, structured `json_schema` insights, streaming SSE interactive chat, and automatic Garmin Health recovery context
- `src/peakpulse/strava_import.py` — Offline Strava Bulk Export ZIP importer (`activities.csv` EN/IT, `.fit`/`.gpx`/`.tcx` + `.gz` parsers, ZSTD Parquet stream generation, laps, 1 km metric splits, polylines, gear, and `media/` photos)
- `src/peakpulse/sync.py` — Resumable Strava 4-phase sync engine (summaries → details/laps/splits/gear → Parquet streams → optional photos) + incremental Garmin Health daily sync &amp; VO2 Max backfill
- `src/peakpulse/sync_manager.py` — Thread-safe background sync controller orchestrating Strava and Garmin Health syncs with cooperative cancellation and live log ring buffer
- `src/peakpulse/desktop.py` — Native GTK/WebKit `pywebview` launcher (with Wayland/X11 window geometry persistence and browser fallback) and `.desktop` installer
- `src/peakpulse/web/app.py` — FastAPI REST endpoints (`/api/overview`, `/api/monthly`, `/api/map`, `/api/activities`, `/api/photos/*`, `/api/records`, `/api/wellness`, `/api/insights/*`, `/api/coach/chat/*`, `/api/integrations/*`, `/api/settings`, `/api/status`, `/api/sync/*`) and SSE streams
- `src/peakpulse/web/static/` — Frontend UI (`index.html`, `styles.css`, `app.js`), offline-bundled `vendor/` (`ECharts`, `Leaflet`, `leaflet.heat`), and packaged `assets/`
- `packaging/flatpak/` — Flatpak manifest, AppStream metadata, desktop entry, and reproducible `.flatpak` bundle builder (`build-flatpak.sh`)
- `tests/` — Unit and API integration tests (`pytest`)

---

## 1. Install via Flatpak (Recommended on Linux)

> [!IMPORTANT]
> **Data Source Options:**
> - **Offline Strava Bulk Export (.zip) — free &amp; no subscription required:** Request your archive on Strava (*Settings → My Account → Download or Delete Your Account*) and import it directly from **Sync &amp; API → Import Strava Export (.zip)** (or via `peakpulse import-strava export.zip`).
> - **Continuous Strava API Delta Sync *(optional)*:** Syncing new activities automatically via the Strava API requires an **active Strava subscription**. You can also bootstrap your history from a ZIP export first and let API delta sync pick up only new workouts later.
> - **Daily Health &amp; Recovery (Garmin Connect Personal API — optional &amp; free):** Generating a Personal API Key on Garmin Connect Web (*Profile &amp; Account → Settings → Personal API Key*) is **free** and does **not** require *Garmin Connect+*.

Download the `.flatpak` bundle from the latest GitHub Release (or build it locally with `./packaging/flatpak/build-flatpak.sh`) and install it:

```bash
flatpak install --user peakpulse-1.1.1-x86_64.flatpak
flatpak run io.github.carloaugx.PeakPulse
```

Once launched, open **Settings → Integrations &amp; API Keys**:
1. **Strava API:** Enter your personal app `Client ID` and `Client Secret` (created on [Strava API Settings](https://www.strava.com/settings/api) with **Authorization Callback Domain** set to `localhost`) and click **Connect Strava**.
2. **Garmin Connect Health API *(optional)*:** Paste your Personal API Key from [Garmin Connect Personal API Key Settings](https://connect.garmin.com/app/settings/personalApiToken) and click **Save API Key** — the **Health** tab appears automatically.
3. **Cloud AI / Local AI *(optional)*:** Configure **Gemini**, **OpenAI**, **Anthropic Claude**, or a local **Ollama / LM Studio** URL (`http://localhost:11434`) — the **Insights** tab appears automatically.

All credentials are encrypted in your Linux system keyring (`~/.var/app/io.github.carloaugx.PeakPulse/config/peakpulse/secrets.enc`), and your local database/streams live under `~/.var/app/io.github.carloaugx.PeakPulse/data/peakpulse/`.

---

## 2. Running from Source (Debian / Ubuntu)

Install Python `>= 3.11`, [`uv`](https://docs.astral.sh/uv/), and the native GTK/WebKit + `libsecret` bindings once:

```bash
sudo apt update
sudo apt install -y \
  python3-gi \
  python3-gi-cairo \
  gir1.2-gtk-3.0 \
  gir1.2-webkit2-4.1 \
  gir1.2-secret-1
```

Then install dependencies and launch PeakPulse:

```bash
uv sync
uv run peakpulse install-desktop   # Optional: installs ~/.local/share/applications/peakpulse.desktop
uv run peakpulse ui                # Launch PeakPulse in a native Linux window
uv run peakpulse ui --browser      # Optional: open in your default web browser
```

---

## 3. CLI Commands &amp; Local Data Layout

```bash
uv run peakpulse import-strava export.zip  # Offline import from Strava Bulk Export ZIP (no subscription needed)
uv run peakpulse sync                      # Incremental delta sync (Strava activities + Garmin Health if configured)
uv run peakpulse sync --wellness-only  # Sync only Garmin Connect daily Health metrics
uv run peakpulse sync --summary-only   # Fast sync of Strava activity summaries only
uv run peakpulse sync --limit 5        # Sync details/streams for up to 5 activities
uv run peakpulse status                # Show archive coverage, Health days, and disk usage
uv run pytest -v                       # Run unit & API test suite
```

When running from source, local data is stored under `data/` (configurable via `PEAKPULSE_DATA_DIR`, gitignored by default):

- `data/peakpulse.db` — SQLite database (`activities`, `laps`, `splits_metric`, `gear`, `activity_photos`, `wellness_daily`, `sync_state`, `place_cache`, `coach_insights`, `coach_goals`, `coach_chat_messages`)
- `data/streams/<year>/<activity_id>.parquet` — ZSTD-compressed per-second telemetry streams
- `data/photos/<year>/<activity_id>/` — Optional locally downloaded activity photos and cached gallery thumbnails (`data/photos/.thumbs/`)
- `data/tokens.json` — Local Strava OAuth2 tokens (`0600`)
- `data/secrets.enc` — AES-256-GCM encrypted API keys backed by OS Keyring (`0600`)

## License

MIT — see [LICENSE](LICENSE).
