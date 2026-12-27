from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import uvicorn
from rich.console import Console

from peakpulse.config import Settings
from peakpulse.web.app import create_app


def _compute_default_window_rect() -> tuple[int, int, int | None, int | None]:
    """Compute 78% of the primary monitor's usable workarea (below GNOME's 80% auto-maximize threshold)."""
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
                    w = max(1000, int(area.width * 0.78))
                    h = max(660, int(area.height * 0.78))
                    x = int(area.x + (area.width - w) // 2)
                    y = int(area.y + (area.height - h) // 2)
                    return w, h, x, y
    except Exception:
        pass
    return 1280, 820, None, None


_WINDOW_GEOM_VERSION = 6


def _load_window_geometry(path: Path, fallback_w: int = 1360, fallback_h: int = 880) -> dict[str, Any]:
    default: dict[str, Any] = {
        "version": _WINDOW_GEOM_VERSION,
        "width": max(1000, int(fallback_w)),
        "height": max(660, int(fallback_h)),
        "maximized": False,
    }
    if not path.exists():
        return default
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("version") != _WINDOW_GEOM_VERSION:
            return default
        w = int(raw.get("width", fallback_w))
        h = int(raw.get("height", fallback_h))
        return {
            "version": _WINDOW_GEOM_VERSION,
            "width": max(1000, min(w, 7680)),
            "height": max(660, min(h, 4320)),
            "maximized": bool(raw.get("maximized", False)),
        }
    except Exception:
        return default


def _save_window_geometry(path: Path, width: int, height: int, maximized: bool) -> None:
    payload = json.dumps(
        {
            "version": _WINDOW_GEOM_VERSION,
            "width": max(1000, min(int(width), 7680)),
            "height": max(660, min(int(height), 4320)),
            "maximized": bool(maximized),
        },
        indent=2,
    ).encode("utf-8")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{secrets.token_hex(3)}")
        tmp.write_bytes(payload)
        os.replace(tmp, path)
    except OSError:
        pass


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

        def_w, def_h, _, _ = _compute_default_window_rect()
        geom_path = settings.data_dir / "window.json"
        geom = _load_window_geometry(geom_path, fallback_w=def_w, fallback_h=def_h)

        window = webview.create_window(
            title="PeakPulse",
            url=url,
            width=int(geom["width"]),
            height=int(geom["height"]),
            maximized=bool(geom["maximized"]),
            min_size=(1000, 660),
            background_color="#F4F6F9",
        )

        def _attach_gtk_geometry_tracker() -> None:
            """Track floating Gtk.Window logical size and maximized state on the GTK main loop."""
            gtk_win = getattr(window, "native", None)
            if gtk_win is None:
                return
            try:
                import gi  # type: ignore[import-untyped]

                gi.require_version("Gdk", "3.0")
                from gi.repository import Gdk, GLib  # type: ignore[import-untyped]
            except Exception:
                return

            non_floating_mask = (
                Gdk.WindowState.MAXIMIZED
                | Gdk.WindowState.FULLSCREEN
                | Gdk.WindowState.ICONIFIED
                | getattr(Gdk.WindowState, "TILED", 0)
                | getattr(Gdk.WindowState, "TOP_TILED", 0)
                | getattr(Gdk.WindowState, "BOTTOM_TILED", 0)
                | getattr(Gdk.WindowState, "LEFT_TILED", 0)
                | getattr(Gdk.WindowState, "RIGHT_TILED", 0)
            )
            max_mask = Gdk.WindowState.MAXIMIZED | Gdk.WindowState.FULLSCREEN

            tracked: dict[str, Any] = {
                "width": int(geom["width"]),
                "height": int(geom["height"]),
                "maximized": bool(geom["maximized"]),
                "non_floating": bool(geom["maximized"]),
                "timer_id": 0,
            }

            def _cancel_timer() -> None:
                tid = tracked["timer_id"]
                if tid:
                    tracked["timer_id"] = 0
                    try:
                        GLib.source_remove(tid)
                    except Exception:
                        pass

            def _current_gdk_state() -> int:
                gdk_w = gtk_win.get_window()
                return int(gdk_w.get_state()) if gdk_w is not None else 0

            def _sample_floating_size() -> bool:
                tracked["timer_id"] = 0
                try:
                    st = _current_gdk_state()
                    is_max = bool(gtk_win.is_maximized() or (st & max_mask))
                    is_nf = bool(is_max or (st & non_floating_mask))
                    tracked["maximized"] = is_max
                    tracked["non_floating"] = is_nf
                    if not is_nf:
                        w, h = gtk_win.get_size()
                        if w >= 1000 and h >= 660:
                            tracked["width"] = int(w)
                            tracked["height"] = int(h)
                            _save_window_geometry(
                                geom_path, tracked["width"], tracked["height"], False
                            )
                except Exception:
                    pass
                return False

            def _on_window_state(_widget: object, event: Any) -> bool:
                st = int(event.new_window_state)
                is_max = bool(st & max_mask)
                is_nf = bool(is_max or (st & non_floating_mask))
                tracked["maximized"] = is_max
                tracked["non_floating"] = is_nf
                if is_nf:
                    _cancel_timer()
                return False

            def _on_size_allocate(_widget: object, _alloc: object) -> None:
                if tracked["non_floating"] or gtk_win.is_maximized():
                    return
                _cancel_timer()
                tracked["timer_id"] = GLib.timeout_add(220, _sample_floating_size)

            def _on_closing() -> None:
                _cancel_timer()
                try:
                    st = _current_gdk_state()
                    is_max = bool(gtk_win.is_maximized() or (st & max_mask))
                    is_nf = bool(is_max or (st & non_floating_mask))
                    tracked["maximized"] = is_max
                    if not is_nf:
                        w, h = gtk_win.get_size()
                        if w >= 1000 and h >= 660:
                            tracked["width"] = int(w)
                            tracked["height"] = int(h)
                except Exception:
                    pass
                _save_window_geometry(
                    geom_path, tracked["width"], tracked["height"], tracked["maximized"]
                )

            gtk_win.connect("window-state-event", _on_window_state)
            gtk_win.connect("size-allocate", _on_size_allocate)
            window.events.closing += _on_closing

        window.events.before_show += _attach_gtk_geometry_tracker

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
            "Comment=Local-first endurance analytics, Garmin health, and AI coach",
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
