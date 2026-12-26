from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn
from rich.console import Console

from peakpulse.config import Settings
from peakpulse.web.app import create_app


def _compute_default_window_rect() -> tuple[int, int, int | None, int | None]:
    """Compute 85% width x 80% height of the primary monitor's usable workarea, centered within it."""
    try:
        import gi  # type: ignore[import-untyped]

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gtk  # type: ignore[import-untyped]

        Gtk.init([])
        display = Gdk.Display.get_default()
        if display is not None:
            monitor = display.get_primary_monitor() or display.get_monitor(0)
            if monitor is not None:
                area = monitor.get_workarea()
                if area.width > 0 and area.height > 0:
                    w = max(1000, int(area.width * 0.85))
                    h = max(660, int(area.height * 0.80))
                    x = int(area.x + (area.width - w) // 2)
                    y = int(area.y + (area.height - h) // 2)
                    return w, h, x, y
    except Exception:
        pass
    return 1360, 880, None, None


def _find_free_port(host: str, preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("Could not find a free local TCP port.")


def _wait_for_server(host: str, port: int, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.25)
            if sock.connect_ex((host, port)) == 0:
                return True
        time.sleep(0.1)
    return False


def _launch_browser_app_fallback(url: str, console: Console) -> subprocess.Popen[bytes] | None:
    """Fallback to Chromium/Chrome/Brave app-mode window if native pywebview is unavailable."""
    for binary in ("google-chrome", "chromium", "chromium-browser", "brave-browser", "vivaldi"):
        exe = shutil.which(binary)
        if exe:
            console.print(f"[cyan]Opening dedicated app window via {binary}...[/cyan]")
            return subprocess.Popen(
                [exe, f"--app={url}", "--window-size=1360,880"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    webbrowser.open(url)
    return None


def launch_desktop_app(
    settings: Settings,
    console: Console,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    browser_only: bool = False,
) -> None:
    """Start the local FastAPI backend and open PeakPulse as a native Linux window."""
    actual_port = _find_free_port(host, port)
    url = f"http://{host}:{actual_port}"
    app = create_app(settings)

    config = uvicorn.Config(app, host=host, port=actual_port, log_level="warning")
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, name="peakpulse-http", daemon=True)
    server_thread.start()

    if not _wait_for_server(host, actual_port):
        raise RuntimeError(f"PeakPulse local server failed to start on {url}")

    console.print(f"[green]PeakPulse server running at[/green] [cyan]{url}[/cyan]")

    if browser_only:
        webbrowser.open(url)
        console.print("Press [bold]Ctrl+C[/bold] to stop PeakPulse.")
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
        return

    try:
        # Expose Linux system GTK/WebKit bindings (python3-gi) inside isolated virtualenvs
        dist_packages = Path("/usr/lib/python3/dist-packages")
        if not os.getenv("FLATPAK_ID") and dist_packages.is_dir() and str(dist_packages) not in sys.path:
            sys.path.append(str(dist_packages))

        try:
            from gi.repository import GLib  # type: ignore[import-untyped]

            GLib.set_prgname(os.getenv("FLATPAK_ID") or "PeakPulse")
            GLib.set_application_name("PeakPulse")
        except Exception:
            pass

        import webview  # type: ignore[import-untyped]

        width, height, x, y = _compute_default_window_rect()
        webview.create_window(
            title="PeakPulse",
            url=url,
            width=width,
            height=height,
            x=x,
            y=y,
            min_size=(1000, 660),
            background_color="#F4F6F9",
        )

        webview_storage = settings.data_dir / "webview"
        webview_storage.mkdir(parents=True, exist_ok=True)
        webview.start(gui="gtk", private_mode=False, storage_path=str(webview_storage))
        server.should_exit = True
    except Exception as exc:
        console.print(
            f"[yellow]Native GTK/WebKit pywebview window could not start ({exc}).[/yellow]\n"
            "[dim]To enable the native GTK/WebKit window on Ubuntu/Debian, run:\n"
            "  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1[/dim]"
        )
        proc = _launch_browser_app_fallback(url, console)
        console.print("Press [bold]Ctrl+C[/bold] to stop PeakPulse.")
        try:
            if proc is not None:
                proc.wait()
            else:
                while server_thread.is_alive():
                    time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.should_exit = True


def install_linux_desktop_entry(project_root: Path | None = None) -> Path:
    """Create a ~/.local/share/applications/peakpulse.desktop launcher for Linux."""
    root = (project_root or Path(__file__).resolve().parents[2]).resolve()
    icon_path = root / "assets" / "icon.png"
    uv_bin = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")

    apps_dir = Path.home() / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    desktop_path = apps_dir / "peakpulse.desktop"

    content = "\n".join(
        [
            "[Desktop Entry]",
            "Version=1.0",
            "Type=Application",
            "Name=PeakPulse",
            "GenericName=Sports Analytics Dashboard",
            "Comment=Local Strava analytics dashboard and incremental sync",
            f'Exec="{uv_bin}" run --directory "{root}" peakpulse ui',
            f"Path={root}",
            f"Icon={icon_path}",
            "Terminal=false",
            "Categories=Sports;Utility;",
            "StartupWMClass=PeakPulse",
            "StartupNotify=true",
            "",
        ]
    )
    desktop_path.write_text(content, encoding="utf-8")
    try:
        os.chmod(desktop_path, 0o755)
    except OSError:
        pass

    updater = shutil.which("update-desktop-database")
    if updater:
        subprocess.run([updater, str(apps_dir)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return desktop_path
