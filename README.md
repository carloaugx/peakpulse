<p align="center">
  <img src="assets/icon.svg" alt="PeakPulse icon" width="96" height="96" />
</p>

<h1 align="center">PeakPulse</h1>

**PeakPulse** — a fast, local-first, Linux-native **Strava analytics dashboard and incremental sync application**, built in **Python** (**SQLite + ZSTD Parquet + FastAPI + pywebview**) to own, explore, and visualize your full training history offline.

<p align="center">
  <img src="assets/screenshots/overview.png" alt="PeakPulse Overview dashboard on Linux" width="760" />
</p>

<details>
<summary><strong>More Screenshots (Monthly, Places &amp; Heatmap, Photos Gallery, Activity Telemetry)</strong></summary>
<br />
<p align="center">
  <img src="assets/screenshots/app.png" alt="PeakPulse Monthly dashboard" width="760" />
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
</details>

## Inspiration & Credits

PeakPulse was built to keep a complete, queryable local archive of personal endurance training data — from high-level yearly volume down to per-second GPS, heart rate, cadence, altitude, and power streams — with automatic delta synchronization and a clean native Linux desktop UI.

PeakPulse is an **independent open-source project** and is not affiliated with, endorsed by, or sponsored by Strava, Inc.

This project was generated using the **[Antigravity](https://antigravity.google/)** AI development tool.

## Features

- **Monthly dashboard (default landing view)** — focused view of the current month with dynamic sport filter (showing only sports performed in that month), **Compare** mode defaulting to *Previous Month* (also *Off*, *Same Month Last Year*, or *Both*), cumulative distance curve, daily volume, session speed/HR trends, **Heart Rate Zones (Z1–Z5) & Polarization** computed locally from per-second Parquet streams, and clickable session list
- **Overview dashboard** — multi-year KPIs, yearly progression, monthly distance & elevation volume, GitHub-style daily activity calendar heatmap, **Annual Relative Effort** (Strava `suffer_score` with local TRIMP fallback and 3-month rolling trend), and **Sport Distribution**
- **Places & Heatmap** — interactive GPS heatmap and route explorer powered by Leaflet + `leaflet.heat` with **Clean Light**, **Dark Matter**, **Satellite**, and **Topographic** basemaps, multi-color heatmaps, routes, pins, and inline legend (*Fire Glow*, *By Sport*, *By Year*), automatic 5 km locality clustering, cached OpenStreetMap Nominatim place names, and *Home Base* / *Fit All* navigation
- **Activities explorer & per-second telemetry** — search by activity title or starting city, filter by **Races Only** (from Strava `workout_type` tags), narrow by distance with an adaptive **dual-handle distance range slider (`min–max km` / `mi`)**, click any column header to sort, and inspect any activity with an interactive GPS route map, zoomable multi-channel ECharts telemetry (heart rate, speed, altitude), and Laps / Metric Splits tables
- **Activity Photos & Google Photos-style gallery (optional, opt-in)** — enable **Activity Photos** in *Settings* to download Strava activity photos locally during sync (`data/photos/<year>/<activity_id>/`), browse them offline in a Google Photos-style day + city flow (splitting different locations visited on the same day, city-only labels with lazy Nominatim caching), filter by sport/year or instant city/title/caption search, keep memory footprint low via cached `420px` JPEG thumbnails (`Pillow`), and open full-resolution images on click in a keyboard-navigable lightbox with one-click jump to the activity
- **Records & Personal Bests** — sport-specific personal records (defaulting to your most practiced sport) across *All Years* or any individual year, featuring clickable session/volume/streak record cards (*Longest Distance*, *Longest Duration*, *Biggest Climb*, *Fastest Session*, *Highest Effort/Power*, *Best Month*, *Best Week*, *Longest Streak*) and a **Best Efforts** table (`400m` to `Marathon` / `50K`) with year-vs-PR comparison and expandable **Top 3 podiums**
- **AI Coach Insights (optional, manual trigger)** — supports both **Cloud AI** (**Google Gemini**, **OpenAI**, **Anthropic Claude**) and **Local AI** (**Ollama**, **LM Studio**, or any OpenAI-compatible server for 100% offline, zero-token coaching) via `httpx` with automatic model discovery (`ListModels`, `/api/tags`, `/v1/models`), grammar-constrained `json_schema` output for local models, clean provider dropdown showing only configured providers, instant zero-token local KPI snapshots (`7d / 30d / 365d`), structured coaching cards (verdict, 7-day review using laps, metric splits pacing/cardiac drift & Strava notes, 30d/365d trends, strengths, watch-outs, and actionable next steps), per-sport saved athlete goals, Italian/English coach output, and persistent SQLite report history with token/offline badges and stale-data indicators
- **Settings, encrypted Integrations & personalization** — dedicated **Settings** panel featuring compact, collapsible **Integrations & API Keys** sections at the top for **Strava API** (with **in-app OAuth2** *Connect / Reconnect / Disconnect*), **Cloud AI (Gemini, OpenAI, Anthropic)**, and **Local AI (Ollama / LM Studio)** (with **Test & Discover Models** and configurable per-provider **Request timeout**) — encrypted at rest with **AES-256-GCM** using your Linux **OS Keyring (`libsecret`)** — alongside SQLite-persisted preferences for **Color scheme** (*Auto* with native GNOME/GTK OS theme detection, *Light*, or *Dark*), **Units of measurement** (*Metric km/m* or *Imperial mi/ft*), **Auto-sync delta on app launch**, **Default sport**, **Activity Photos**, **AI coach Insights**, and **Check for updates** (highlighting the sidebar GitHub button whenever a newer GitHub Release is available)
- **Sync & API Control Panel** — live progress bar, real-time Server-Sent Events (SSE) log console, Strava 15-minute and daily API quota gauges, OAuth connection status, and local archive coverage & disk usage
- **Resumable incremental delta sync** — fetches only new activities after the latest saved activity (with a 7-day overlap window to catch recent edits and newly added photos without duplicates), automatically waits for 15-minute rate-limit resets, and pauses cleanly before the daily quota so multi-year backfills resume seamlessly
- **Hybrid SQLite + Parquet (+ optional Photos) storage** — relational metadata, laps, metric splits, gear, photo metadata, place-name cache, app settings, and saved AI coach insights/goals in SQLite (`peakpulse.db`, WAL mode), paired with ZSTD-compressed per-second telemetry streams in Apache Parquet (`streams/<year>/<activity_id>.parquet`) and optional local photo files (`photos/`)
- **Self-contained Flatpak & native Linux desktop integration** — packaged as a self-contained **Flatpak** (`io.github.carloaugx.PeakPulse`) with offline-bundled frontend libraries (`ECharts`, `Leaflet`, `leaflet.heat`), XDG data/config directories, native GTK/WebKit window rendering via `pywebview` with persistent window size & maximized state across launches, and a 1-command `.desktop` launcher for source installs
- **Security-first, local-only design** — local HTTP server binds exclusively to `127.0.0.1` with `TrustedHostMiddleware`, blocks cross-origin `POST`/`DELETE` requests (`403`), sets strict security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), validates a cryptographic OAuth2 `state` parameter against CSRF, encrypts API credentials via OS Keyring (`libsecret` + AES-256-GCM `secrets.enc`, atomic `0600`, never echoed back to the frontend), writes OAuth tokens atomically with `0600` POSIX permissions (no TOCTOU window), parameterizes all SQL queries with allowlisted sort columns, enforces HTTPS-only/anti-SSRF + size limits on CDN photo downloads and Pillow decompression-bomb caps, escapes all HTML attributes, and enforces path-traversal checks on Parquet and photo files

## Modular Architecture

PeakPulse combines a modular Python sync/storage engine with an embedded FastAPI + ECharts + Leaflet frontend rendered in a native `pywebview` window:

- `src/peakpulse/cli.py` — Typer CLI entry point (`auth`, `sync`, `status`, `ui`, `install-desktop`)
- `src/peakpulse/config.py` — XDG & Flatpak-aware path resolution, `.env` fallback, and settings loading
- `src/peakpulse/secrets_store.py` — Encrypted API secrets store (OS Keyring `libsecret` + AES-256-GCM `secrets.enc` with atomic `0600` writes)
- `src/peakpulse/auth.py` — Localhost OAuth2 flow with CSRF `state` verification, `0600` token persistence, and automatic token refresh
- `src/peakpulse/client.py` — Strava API v3 HTTP client (`httpx`) with dynamic `X-ReadRateLimit-*` header tracking, retry handling, and persistent HTTPS CDN photo downloader
- `src/peakpulse/storage.py` — SQLite WAL schema, idempotent upserts, ZSTD Parquet stream writer/reader, cached `Pillow` photo thumbnail generator, HR zone / Relative Effort / Personal Best / Insight analytics queries
- `src/peakpulse/coach.py` — Multi-provider AI Coach client (Gemini, OpenAI, Anthropic, and Local AI via Ollama / OpenAI-compatible endpoints), live model discovery (`/api/tags`, `/v1/models`, cloud `ListModels`), structured `json_schema` output, and report normalization
- `src/peakpulse/sync.py` — 4-phase resumable sync engine (summaries → details/laps/splits/gear → per-second Parquet streams → optional local activity photos)
- `src/peakpulse/sync_manager.py` — Thread-safe background sync controller with cooperative cancellation and live log ring buffer
- `src/peakpulse/desktop.py` — Native GTK/WebKit `pywebview` launcher (with browser fallback) and Freedesktop `.desktop` installer
- `src/peakpulse/web/app.py` — FastAPI REST endpoints (`/api/overview`, `/api/monthly`, `/api/map`, `/api/activities`, `/api/photos/*`, `/api/records`, `/api/insights/*`, `/api/integrations/*`, `/api/settings`, `/api/status`, `/api/sync/*`) and SSE stream
- `src/peakpulse/web/static/` — Frontend UI (`index.html`, `styles.css`, `app.js`), offline-bundled `vendor/` (`ECharts`, `Leaflet`, `leaflet.heat`), and packaged `assets/`
- `packaging/flatpak/` — Flatpak manifest, AppStream metadata, desktop entry, and reproducible `.flatpak` bundle builder (`build-flatpak.sh`)
- `assets/` — Vector (`icon.svg`) and raster (`icon.png`) Papirus-style application icons
- `tests/` — Unit and API integration tests (`pytest`)

---

## 1. Install via Flatpak (Recommended on Linux)

> [!IMPORTANT]
> **Prerequisite — Active Strava Subscription:** PeakPulse relies on the Strava API to sync your activities, telemetry streams, and metadata. An **active Strava subscription** is required to use the Strava API, making it a prerequisite for running PeakPulse.

Download the `.flatpak` bundle from the latest GitHub Release (or build it locally with `./packaging/flatpak/build-flatpak.sh`) and install it:

```bash
flatpak install --user peakpulse-0.9.0-x86_64.flatpak
flatpak run io.github.carloaugx.PeakPulse
```

Once launched, open **Settings → Integrations & API Keys** to enter your Strava `Client ID` / `Client Secret` (with **Authorization Callback Domain** set to `localhost` on [Strava API Settings](https://www.strava.com/settings/api)), click **Connect Strava**, and optionally configure **Cloud AI** (Gemini / OpenAI / Anthropic) or **Local AI** (Ollama / LM Studio). All credentials are stored encrypted in your system keyring.

*(Flatpak data is stored under `~/.var/app/io.github.carloaugx.PeakPulse/data/peakpulse/` and encrypted secrets under `~/.var/app/io.github.carloaugx.PeakPulse/config/peakpulse/`.)*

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

You can configure Strava and AI Coach keys directly from **Settings → Integrations & API Keys** (encrypted via OS Keyring), or alternatively via `.env` + `uv run peakpulse auth` for CLI-only usage.

---

## 3. CLI Commands & Local Data Layout

```bash
uv run peakpulse sync                 # Incremental delta sync (details + per-second streams)
uv run peakpulse sync --summary-only  # Fast sync of activity summaries only
uv run peakpulse sync --limit 5       # Sync details/streams for up to 5 activities
uv run peakpulse status               # Show archive coverage and disk usage
uv run pytest -v                      # Run unit & API test suite
```

All local data is stored under `data/` (configurable via `PEAKPULSE_DATA_DIR` in `.env`, gitignored by default):

- `data/peakpulse.db` — SQLite database (`activities`, `laps`, `splits_metric`, `gear`, `activity_photos`, `sync_state`, `place_cache`, `coach_insights`, `coach_goals`)
- `data/streams/<year>/<activity_id>.parquet` — ZSTD-compressed per-second telemetry streams
- `data/photos/<year>/<activity_id>/` — Optional locally downloaded activity photos and cached gallery thumbnails (`data/photos/.thumbs/`)
- `data/tokens.json` — Local Strava OAuth2 tokens (`0600`)

## License

MIT — see [LICENSE](LICENSE).
