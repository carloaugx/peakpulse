from __future__ import annotations

from pathlib import Path
import secrets
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from peakpulse.auth import build_authorize_url, load_tokens, run_local_oauth_flow
from peakpulse.client import StravaClient
from peakpulse.config import load_settings
from peakpulse.desktop import install_linux_desktop_entry, launch_desktop_app
from peakpulse.garmin_client import GarminPersonalClient
from peakpulse.storage import Storage
from peakpulse.strava_import import import_strava_export_zip
from peakpulse.sync import SyncReport, run_sync, run_wellness_sync

app = typer.Typer(
    name="peakpulse",
    help="PeakPulse — Local-first endurance analytics, Garmin health sync, and AI coach (SQLite + Parquet).",
    no_args_is_help=True,
)
console = Console()


def _fmt_bytes(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


@app.command()
def auth(
    no_browser: bool = typer.Option(
        False,
        "--no-browser",
        help="Do not open the browser automatically (only print the authorization URL).",
    ),
    data_dir: Optional[Path] = typer.Option(
        None, "--data-dir", help="Local directory for SQLite DB, Parquet files, and tokens."
    ),
) -> None:
    """Run the Strava OAuth2 authorization flow (only required once)."""
    settings = load_settings(data_dir=data_dir)
    settings.ensure_dirs()
    try:
        client_id, _ = settings.require_credentials()
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1)

    oauth_state = secrets.token_urlsafe(24)
    url = build_authorize_url(client_id, settings.oauth_port, state=oauth_state)
    console.print("[bold]PeakPulse — Strava OAuth2 Authentication[/bold]")
    console.print(f"Listening on [cyan]http://localhost:{settings.oauth_port}/callback[/cyan]")
    console.print(f"If your browser does not open automatically, visit:\n[underline]{url}[/underline]\n")

    try:
        _, tokens = run_local_oauth_flow(
            settings, open_browser=not no_browser, state=oauth_state
        )
    except Exception as exc:
        console.print(f"[red]Authentication failed:[/red] {exc}")
        raise typer.Exit(code=1)

    who = tokens.athlete_name or str(tokens.athlete_id or "athlete")
    console.print(
        f"[green]Authentication completed for {who}![/green]\n"
        f"Tokens saved to [cyan]{settings.tokens_path}[/cyan]."
    )


@app.command()
def sync(
    full: bool = typer.Option(
        False,
        "--full",
        help="Rescan the entire activity list instead of performing a delta sync.",
    ),
    lookback_days: int = typer.Option(
        7,
        "--lookback-days",
        min=0,
        help="Overlap window in days to capture recent edits (default: 7).",
    ),
    summary_only: bool = typer.Option(
        False,
        "--summary-only",
        help="Only fetch activity summaries (skip details and per-second streams).",
    ),
    no_details: bool = typer.Option(
        False, "--no-details", help="Skip fetching activity details, laps, and splits."
    ),
    no_streams: bool = typer.Option(
        False, "--no-streams", help="Skip fetching per-second activity streams."
    ),
    wellness_only: bool = typer.Option(
        False, "--wellness-only", help="Only sync daily Health metrics from Garmin Connect Personal API."
    ),
    no_wellness: bool = typer.Option(
        False, "--no-wellness", help="Skip syncing daily Health metrics from Garmin Connect Personal API."
    ),
    limit: Optional[int] = typer.Option(
        None,
        "--limit",
        min=1,
        help="Maximum number of activity details/streams to fetch in this run.",
    ),
    wait: bool = typer.Option(
        True,
        "--wait/--no-wait",
        help="Automatically wait for the 15-minute rate limit reset when reached.",
    ),
    data_dir: Optional[Path] = typer.Option(
        None, "--data-dir", help="Local directory for SQLite DB, Parquet files, and tokens."
    ),
) -> None:
    """Sync new Strava activities locally (delta + details + streams)."""
    settings = load_settings(data_dir=data_dir)
    settings.ensure_dirs()

    include_details = not summary_only and not no_details
    include_streams = not summary_only and not no_streams

    try:
        report = SyncReport()
        with Storage(settings.db_path, settings.streams_dir) as storage:
            if not wellness_only and load_tokens(settings.tokens_path):
                with StravaClient(settings) as client:
                    photos_enabled = storage.get_sync_state("photos_enabled") == "true"
                    report = run_sync(
                        client=client,
                        storage=storage,
                        console=console,
                        full=full,
                        lookback_days=lookback_days,
                        include_details=include_details,
                        include_streams=include_streams,
                        include_photos=(not summary_only and photos_enabled),
                        limit=limit,
                        wait_on_short_limit=wait,
                    )
            elif not wellness_only and not settings.has_garmin_credentials:
                raise RuntimeError(
                    "No sync source configured. Run `peakpulse auth` for Strava or configure Garmin Connect in Settings."
                )

            if (wellness_only or not no_wellness) and settings.has_garmin_credentials and not report.cancelled:
                with GarminPersonalClient(settings) as garmin_client:
                    w_ins, w_upd, _ = run_wellness_sync(
                        client=garmin_client,
                        storage=storage,
                        console=console,
                        full=full,
                        lookback_days=max(lookback_days, 14),
                    )
                    report.wellness_days_inserted = w_ins
                    report.wellness_days_updated = w_upd
            elif wellness_only and not settings.has_garmin_credentials:
                raise RuntimeError(
                    "Garmin Connect Personal API Key not configured. Configure it in Settings → Integrations."
                )
            stats = storage.get_stats()
    except KeyboardInterrupt:
        console.print(
            "\n[yellow]Sync interrupted by user. All progress so far has been saved; "
            "run `uv run peakpulse sync` again to resume.[/yellow]"
        )
        raise typer.Exit(code=130)
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1)

    console.print()
    table = Table(title="PeakPulse Sync Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", justify="right")
    table.add_row("New activities", str(report.summaries_inserted))
    table.add_row("Updated activities", str(report.summaries_updated))
    table.add_row("Details/laps synced", str(report.details_synced))
    table.add_row("Parquet streams synced", str(report.streams_synced))
    table.add_row("Per-second points saved", f"{report.stream_points_saved:,}")
    if report.photos_synced or report.photos_downloaded:
        table.add_row("Photos downloaded", str(report.photos_downloaded))
    if report.wellness_days_inserted or report.wellness_days_updated:
        table.add_row(
            "Health days synced",
            f"+{report.wellness_days_inserted} new, {report.wellness_days_updated} updated",
        )
    table.add_row("Total local activities", str(stats["total_activities"]))
    table.add_row(
        "Details coverage",
        f"{stats['details_synced']}/{stats['total_activities']}",
    )
    table.add_row(
        "Streams coverage",
        f"{stats['streams_synced']}/{stats['total_activities']}",
    )
    console.print(table)

    if report.stopped_by_rate_limit == "daily":
        console.print(
            "[yellow]Strava daily API limit reached. "
            "All progress so far has been saved: run `uv run peakpulse sync` again "
            "after midnight UTC to resume automatically from where it left off.[/yellow]"
        )
    elif report.stopped_by_rate_limit == "short_term":
        console.print(
            "[yellow]15-minute API rate limit reached (--no-wait mode). "
            "Run the command again in a few minutes to continue.[/yellow]"
        )


@app.command("import-strava")
def import_strava(
    zip_path: Path = typer.Argument(
        ...,
        exists=True,
        dir_okay=False,
        readable=True,
        help="Path to the official Strava Bulk Export .zip archive.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Overwrite activities that already exist in the local archive.",
    ),
    photos: bool = typer.Option(
        False,
        "--photos",
        help="Also import activity photos from the archive's media/ folder.",
    ),
    data_dir: Optional[Path] = typer.Option(
        None, "--data-dir", help="Local directory for SQLite DB, Parquet files, and tokens."
    ),
) -> None:
    """Import activities, per-second telemetry, laps, and photos from a Strava Export ZIP (offline, no API subscription required)."""
    settings = load_settings(data_dir=data_dir)
    settings.ensure_dirs()

    try:
        with Storage(settings.db_path, settings.streams_dir) as storage:
            report = import_strava_export_zip(
                zip_path=zip_path,
                storage=storage,
                console=console,
                overwrite=overwrite,
                import_photos=photos,
            )
            stats = storage.get_stats()
    except KeyboardInterrupt:
        console.print(
            "\n[yellow]Import interrupted by user. All activities imported so far have been saved.[/yellow]"
        )
        raise typer.Exit(code=130)
    except Exception as exc:
        console.print(f"[red]Import failed:[/red] {exc}")
        raise typer.Exit(code=1)

    console.print()
    table = Table(title="PeakPulse Strava Export Import Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", justify="right")
    table.add_row("Archive rows", str(report.total_rows))
    table.add_row("New activities imported", str(report.activities_inserted))
    table.add_row("Updated activities", str(report.activities_updated))
    table.add_row("Skipped (already present)", str(report.activities_skipped))
    table.add_row("Parquet streams imported", str(report.streams_imported))
    table.add_row("Per-second points saved", f"{report.stream_points_saved:,}")
    table.add_row("Laps imported", str(report.laps_imported))
    if report.photos_imported:
        table.add_row("Photos imported", str(report.photos_imported))
    if report.errors:
        table.add_row("Skipped/errored rows", str(report.errors))
    table.add_row("Total local activities", str(stats["total_activities"]))
    console.print(table)


@app.command()
def status(
    data_dir: Optional[Path] = typer.Option(
        None, "--data-dir", help="Local directory for SQLite DB, Parquet files, and tokens."
    ),
) -> None:
    """Show local archive status and disk usage."""
    settings = load_settings(data_dir=data_dir)
    if not settings.db_path.exists():
        console.print(
            f"[yellow]No database found at {settings.db_path}. "
            f"Run `uv run peakpulse sync` first.[/yellow]"
        )
        return

    with Storage(settings.db_path, settings.streams_dir) as storage:
        stats = storage.get_stats()

    table = Table(title=f"PeakPulse Local Archive ({settings.data_dir})")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", justify="right")
    table.add_row("Total activities", str(stats["total_activities"]))
    table.add_row(
        "Details synced",
        f"{stats['details_synced']}/{stats['total_activities']}",
    )
    table.add_row(
        "Streams synced",
        f"{stats['streams_synced']}/{stats['total_activities']} "
        f"({stats['streams_with_data']} with telemetry)",
    )
    table.add_row("Per-second stream points", f"{stats['total_stream_points']:,}")
    table.add_row("Saved laps", str(stats["laps_count"]))
    table.add_row("Gear items", str(stats["gear_count"]))
    if stats.get("wellness_days"):
        table.add_row("Health/Wellness days", str(stats["wellness_days"]))
    table.add_row("Oldest activity", str(stats["oldest_activity"] or "-"))
    table.add_row("Newest activity", str(stats["newest_activity"] or "-"))
    table.add_row("SQLite size", _fmt_bytes(stats["db_bytes"]))
    table.add_row("Parquet streams size", _fmt_bytes(stats["parquet_bytes"]))
    if stats.get("photos_count"):
        table.add_row("Saved photos", str(stats["photos_count"]))
        table.add_row("Photos size", _fmt_bytes(stats.get("photos_bytes", 0)))
    table.add_row(
        "Total disk usage",
        _fmt_bytes(stats["db_bytes"] + stats["parquet_bytes"] + stats.get("photos_bytes", 0)),
    )
    console.print(table)

    if stats["top_sports"]:
        sport_table = Table(title="Top Sports")
        sport_table.add_column("Sport", style="green")
        sport_table.add_column("Activities", justify="right")
        for sport, count in stats["top_sports"]:
            sport_table.add_row(sport, str(count))
        console.print(sport_table)


@app.command()
def ui(
    port: int = typer.Option(
        8765, "--port", min=1024, max=65535, help="Local TCP port for the PeakPulse server."
    ),
    browser: bool = typer.Option(
        False,
        "--browser",
        help="Open in your default web browser instead of a native desktop window.",
    ),
    data_dir: Optional[Path] = typer.Option(
        None, "--data-dir", help="Local directory for SQLite DB, Parquet files, and tokens."
    ),
) -> None:
    """Launch the PeakPulse desktop dashboard and Sync & API Control Panel."""
    settings = load_settings(data_dir=data_dir)
    settings.ensure_dirs()
    launch_desktop_app(settings, console, port=port, browser_only=browser)


@app.command("install-desktop")
def install_desktop() -> None:
    """Install the PeakPulse Linux application launcher (.desktop) with its icon."""
    desktop_path = install_linux_desktop_entry()
    console.print(
        f"[green]Linux desktop launcher installed:[/green] [cyan]{desktop_path}[/cyan]\n"
        "You can now search for [bold]PeakPulse[/bold] in your application menu and pin it to your dock."
    )


if __name__ == "__main__":
    app()
