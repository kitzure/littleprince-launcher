#!/usr/bin/env python3
"""
Little Prince Launcher (macOS) - Flash runtime setup and launcher bridge.

The publisher only shipped a Windows Flash browser (Electron 4 + Pepper Flash),
so on macOS the launcher pairs:
  * Chromium M87 (revision 812851) - the final Chromium release supporting PPAPI
    Pepper Flash, fetched once on demand into macos/runtime/;
  * Pepper Flash Player 32.0.0.465 - shipped in macos/runtime/PepperFlashPlayer.plugin
    with its original Developer ID signature intact, configured via a sandboxed
    Pepper Data mms.cfg allowlist for localhost and the game domains.

Nothing is installed system-wide and no administrator rights or /etc/hosts edits
are needed. Exposes find(), patch(), download() and launch() so launcher_web.py
and Start_Server_GUI.pyw drive macOS one-press Play identically to Windows.
"""

import argparse
import json
import os
import plistlib
import shutil
import ssl
import stat
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUNTIME = HERE / "runtime"
PLUGIN = RUNTIME / "PepperFlashPlayer.plugin"
PLUGIN_BIN = PLUGIN / "Contents" / "MacOS" / "PepperFlashPlayer"

CHROMIUM_REV = "812851"                 # M87 - last Chromium branch with Pepper Flash
CHROMIUM_URL = (
    "https://commondatastorage.googleapis.com/chromium-browser-snapshots/"
    "Mac/%s/chrome-mac.zip" % CHROMIUM_REV
)
CHROMIUM_APPROX_BYTES = 138103200

GAME_ORIGINS = (
    "http://www.little-prince.com.hk",
    "http://little-prince.com.hk",
    "http://www1.little-prince.com.hk",
    "http://horoscope.little-prince.com.hk",
    "http://www.sunnyinteractive.com",
    "http://file.sunnyinteractive.com",
    "http://www.starwish-fair.com",
)


def _ca_context():
    """Verify HTTPS reliably on python.org and standalone builds on macOS."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:                                                 # noqa: BLE001
        pass
    if sys.platform == "darwin" and os.path.isfile("/etc/ssl/cert.pem"):
        try:
            return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
        except Exception:                                             # noqa: BLE001
            pass
    return ssl.create_default_context()


def chromiums(runtime_dir: Path = RUNTIME):
    if not runtime_dir.exists():
        return []
    return sorted(runtime_dir.glob("**/Chromium.app"), key=lambda p: -p.stat().st_mtime)


def chromium_binary(runtime_dir: Path = RUNTIME):
    for app in chromiums(runtime_dir):
        exe = app / "Contents" / "MacOS" / "Chromium"
        if exe.is_file():
            return exe
    return None


def plugin_version():
    info = PLUGIN / "Contents" / "Info.plist"
    if not info.is_file():
        return None
    try:
        with info.open("rb") as fh:
            return plistlib.load(fh).get("CFBundleVersion")
    except Exception:                                                 # noqa: BLE001
        return None


def plugin_ready():
    return PLUGIN_BIN.is_file() and plugin_version() is not None


def find(_root: Path = None):
    """Match lpo/fetch_browser.py: (exe_path, is_ours)."""
    exe = chromium_binary()
    if exe is not None and plugin_ready():
        return exe, True
    return None, False


def rosetta_needed():
    """True on Apple Silicon when Rosetta 2 is not installed yet (M87 is x86_64)."""
    if sys.platform != "darwin" or os.uname().machine != "arm64":
        return False
    try:
        return subprocess.run(
            ["arch", "-x86_64", "/usr/bin/true"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        ).returncode != 0
    except Exception:                                                 # noqa: BLE001
        return True


def install_rosetta(log=print):
    if not rosetta_needed():
        return True
    log("Rosetta 2 is required to run Chromium M87 + Pepper Flash (x86_64) on Apple Silicon.")
    try:
        rc = subprocess.call([
            "/usr/sbin/softwareupdate",
            "--install-rosetta",
            "--agree-to-license",
        ])
    except Exception as exc:                                          # noqa: BLE001
        log("could not run softwareupdate: %s" % exc)
        rc = 1
    if not rosetta_needed():
        log("Rosetta 2 is ready.")
        return True
    log("Rosetta 2 is still missing (exit %s). Run in Terminal once:" % rc)
    log("    softwareupdate --install-rosetta --agree-to-license")
    return False


def clear_quarantine(path):
    try:
        subprocess.run(
            ["xattr", "-dr", "com.apple.quarantine", str(path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
    except Exception:                                                 # noqa: BLE001
        pass


def patch(_browser_dir: Path = None, portal: str = None,
          online_port: int = 8080, cloud_port: int = 8081, log=print) -> bool:
    """Pre-allow Flash in Chromium Preferences and write Pepper Data mms.cfg allowlist."""
    if portal:
        try:
            host_part = portal.split("//", 1)[-1].split("/", 1)[0]
            if ":" in host_part:
                online_port = int(host_part.split(":", 1)[1])
        except ValueError:
            pass

    profile_default = RUNTIME / "profile" / "Default"
    prefs_path = profile_default / "Preferences"
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    prefs = {}
    if prefs_path.is_file():
        try:
            prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
        except Exception:                                             # noqa: BLE001
            prefs = {}

    now_ts = str(int(time.time()))
    origins = list(GAME_ORIGINS)
    for port in sorted(set((online_port, cloud_port, 8080, 8081, 8950))):
        origins.append("http://127.0.0.1:%d" % port)
        origins.append("http://localhost:%d" % port)

    allow = prefs.get("profile", {}).get("content_settings", {}).get("exceptions", {}).get("flash_plugin", {})
    if not isinstance(allow, dict):
        allow = {}
    for origin in origins:
        allow["%s,*" % origin] = {"setting": 1, "last_modified": now_ts}

    prefs.setdefault("profile", {}).setdefault("content_settings", {}).setdefault("exceptions", {})["flash_plugin"] = allow
    prefs.setdefault("profile", {}).setdefault("default_content_setting_values", {})["plugins"] = 1
    prefs.setdefault("browser", {})["check_default_browser"] = False
    prefs_path.write_text(json.dumps(prefs), encoding="utf-8")

    # Pepper Flash 32.0.0.465 enforces Adobe's 2021 EOL block unless mms.cfg
    # explicitly allowlists the active origins. Keeping this in Pepper Data leaves
    # PepperFlashPlayer.plugin's original Apple/Adobe code signature untouched.
    mms_dir = profile_default / "Pepper Data" / "Shockwave Flash" / "System"
    mms_dir.mkdir(parents=True, exist_ok=True)
    mms_lines = [
        "SilentAutoUpdateEnable=0",
        "AutoUpdateDisable=1",
        "EOLUninstallDisable=1",
        "EnableAllowList=1",
        "AllowListRootMovieOnly=1",
        "AllowListUrlPattern=http://127.0.0.1/",
        "AllowListUrlPattern=http://localhost/",
    ]
    for origin in origins:
        mms_lines.append("AllowListUrlPattern=%s/" % origin.rstrip("/"))
    (mms_dir / "mms.cfg").write_text("\n".join(mms_lines) + "\n", encoding="utf-8")

    if PLUGIN.exists():
        clear_quarantine(PLUGIN)
    exe = chromium_binary()
    if exe is not None:
        clear_quarantine(exe.parent.parent)
    log("  configured macOS Flash profile and mms.cfg allowlist (port %d)" % online_port)
    return True


def _extract_mac_zip(zip_path: Path, dest: Path):
    """Extract a macOS .app archive while preserving .framework symlinks and mode bits."""
    if os.path.isfile("/usr/bin/ditto"):
        rc = subprocess.call(["/usr/bin/ditto", "-x", "-k", str(zip_path), str(dest)])
        if rc == 0:
            return
    if os.path.isfile("/usr/bin/unzip"):
        rc = subprocess.call(["/usr/bin/unzip", "-q", "-o", str(zip_path), "-d", str(dest)])
        if rc == 0:
            return
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest)


def download(_dest: Path = None, log=print, cancel=None) -> bool:
    """Fetch Chromium M87 once into macos/runtime/ and configure Pepper Flash."""
    if not plugin_ready():
        log("  PepperFlashPlayer.plugin is missing from %s" % PLUGIN)
        return False
    if chromium_binary() is not None:
        patch(log=log)
        return True

    RUNTIME.mkdir(parents=True, exist_ok=True)
    part = RUNTIME / ("chrome-mac-%s.zip.part" % CHROMIUM_REV)
    zip_path = RUNTIME / ("chrome-mac-%s.zip" % CHROMIUM_REV)

    if not zip_path.is_file():
        log("  downloading Chromium M87 (Flash runtime): %s" % CHROMIUM_URL)
        fetched = False
        try:
            req = urllib.request.Request(
                CHROMIUM_URL,
                headers={"User-Agent": "LittlePrinceLauncher/1.2"},
            )
            with urllib.request.urlopen(req, timeout=90, context=_ca_context()) as resp, \
                    part.open("wb") as fh:
                total = int(resp.headers.get("Content-Length") or CHROMIUM_APPROX_BYTES)
                done = 0
                while True:
                    if cancel is not None and cancel.is_set():
                        log("  cancelled")
                        return False
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    log("  %.1f / %.1f MB" % (done / 1e6, total / 1e6))
            if zipfile.is_zipfile(part):
                part.replace(zip_path)
                fetched = True
            else:
                part.unlink(missing_ok=True)
        except Exception as exc:                                      # noqa: BLE001
            log("  urllib fetch failed (%s), retrying with /usr/bin/curl" % exc)
            part.unlink(missing_ok=True)

        if not fetched and os.path.isfile("/usr/bin/curl"):
            rc = subprocess.call([
                "/usr/bin/curl", "-fL", "--retry", "2", "--connect-timeout", "30",
                "-A", "LittlePrinceLauncher/1.2", "-o", str(part), CHROMIUM_URL,
            ])
            if rc == 0 and part.is_file() and zipfile.is_zipfile(part):
                part.replace(zip_path)
                fetched = True
            else:
                part.unlink(missing_ok=True)

        if not fetched:
            return False

    log("  unpacking Chromium M87 into %s" % RUNTIME)
    try:
        _extract_mac_zip(zip_path, RUNTIME)
    finally:
        zip_path.unlink(missing_ok=True)

    exe = chromium_binary()
    if exe is None:
        log("  Chromium.app was not found after extraction")
        return False

    clear_quarantine(exe.parent.parent)
    clear_quarantine(PLUGIN)
    for p in exe.parent.parent.rglob("*"):
        if p.is_file() and not p.is_symlink() and "MacOS" in p.parts:
            try:
                p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError:
                pass
    try:
        PLUGIN_BIN.chmod(PLUGIN_BIN.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass

    install_rosetta(log=log)
    patch(log=log)
    log("  Chromium M87 + Pepper Flash ready: %s" % exe)
    return True


def launch(exe, url=None, relay_port=8900, online_port=8080, cloud_port=8081, log=print) -> bool:
    """Start Chromium M87 with Pepper Flash and the local HTTP proxy relay."""
    exe = Path(exe) if exe else chromium_binary()
    if exe is None or not exe.is_file():
        log("Chromium M87 is not installed yet.")
        return False
    if not plugin_ready():
        log("PepperFlashPlayer.plugin is missing from %s" % PLUGIN)
        return False
    if rosetta_needed() and not install_rosetta(log=log):
        return False

    patch(online_port=online_port, cloud_port=cloud_port, log=lambda _m: None)
    version = plugin_version() or "32.0.0.465"
    target = url or ("http://127.0.0.1:%d/LP/personal/" % online_port)
    args = [
        str(exe),
        "--ppapi-flash-path=%s" % PLUGIN_BIN,
        "--ppapi-flash-version=%s" % version,
        "--proxy-server=http://127.0.0.1:%d" % relay_port,
        "--proxy-bypass-list=127.0.0.1;localhost",
        "--user-data-dir=%s" % (RUNTIME / "profile"),
        "--allow-outdated-plugins",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate,MediaRouter",
        "--window-size=1280,800",
        target,
    ]
    try:
        subprocess.Popen(
            args,
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception as exc:                                          # noqa: BLE001
        log("could not start Chromium: %s" % exc)
        if ("Bad CPU type" in str(exc) or "Errno 86" in str(exc)) and install_rosetta(log=log):
            try:
                subprocess.Popen(
                    args,
                    cwd=str(ROOT),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except Exception as exc2:                                 # noqa: BLE001
                log("could not start Chromium: %s" % exc2)
        return False


def report(log=print):
    log("Package folder : %s" % ROOT)
    exe = chromium_binary()
    log("Chromium       : %s" % (exe or "not downloaded yet (fetched automatically on first Play)"))
    if plugin_ready():
        log("Pepper Flash   : %s (%s)" % (plugin_version(), PLUGIN_BIN))
    else:
        log("Pepper Flash   : MISSING (%s)" % PLUGIN_BIN)
    if sys.platform == "darwin" and rosetta_needed():
        log("Rosetta 2      : missing (run: softwareupdate --install-rosetta --agree-to-license)")
    return exe, plugin_ready()


def main():
    ap = argparse.ArgumentParser(description="Set up the macOS Flash runtime (Chromium M87 + Pepper Flash).")
    ap.add_argument("--check", action="store_true", help="report status only")
    args = ap.parse_args()

    if args.check:
        exe, ok = report()
        return 0 if (exe and ok) else 1
    if not download(log=print):
        return 1
    report()
    return 0


if __name__ == "__main__":
    sys.exit(main())
