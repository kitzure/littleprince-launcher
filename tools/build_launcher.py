#!/usr/bin/env python3
"""Build a release archive for Windows or macOS.

    python tools/build_launcher.py [--out DIR] [--zip NAME] [--skip-exe] [--skip-python]

On Windows:
    littleprince-launcher/
        Little Prince Launcher.exe, WebView2Loader.dll, README.md
        app/   the package + app/runtime/python/ (embeddable Python + Pillow)

On macOS:
    littleprince-launcher/
        Little Prince Launcher.app, LittlePrinceLauncher.command, README.md
        app/   the package + macos/runtime/PepperFlashPlayer.plugin
               + app/runtime/python/ (standalone Python + Pillow, unless --skip-python)
"""
import argparse
import hashlib
import json
import os
import platform
import plistlib
import shutil
import ssl
import stat
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CACHE = REPO / "tools" / ".cache"
APP = REPO / "launcher-app"
EXE_NAME = "Little Prince Launcher.exe"
MAC_APP_NAME = "Little Prince Launcher.app"

SKIP_PREFIXES_COMMON = ("docs/", "tools/", "launcher-app/")
SKIP_FILES_COMMON = ("banner.jpeg", ".gitignore", ".gitattributes")


def _ssl_ctx():
    if sys.platform == "darwin" and os.path.isfile("/etc/ssl/cert.pem"):
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return ssl.create_default_context()


def fetch(url, dest):
    if dest.is_file() and dest.stat().st_size:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print("downloading", url)
    req = urllib.request.Request(url, headers={"User-Agent": "littleprince-launcher-build"})
    with urllib.request.urlopen(req, timeout=300, context=_ssl_ctx()) as r, \
            open(str(dest) + ".part", "wb") as fh:
        shutil.copyfileobj(r, fh, 1 << 20)
    os.replace(str(dest) + ".part", dest)
    return dest


def build_binary(is_mac):
    env = dict(os.environ)
    extra = [Path.home() / ".cargo" / "bin"]
    if not is_mac:
        extra.append(Path.home() / ".mingw64-winlibs" / "mingw64" / "bin")
    env["PATH"] = os.pathsep.join([str(p) for p in extra if p.is_dir()] + [env.get("PATH", "")])
    subprocess.run(["cargo", "build", "--release"], cwd=APP, env=env, check=True)
    bin_name = "littleprince-launcher" if is_mac else "littleprince-launcher.exe"
    exe = APP / "target" / "release" / bin_name
    if not exe.is_file():
        sys.exit("the build did not produce %s" % exe)
    return exe


def python_runtime_windows(dest):
    """The embeddable Python + Pillow, unpacked into dest (runtime/python)."""
    ver = platform.python_version()
    tag = "cp%d%d" % sys.version_info[:2]
    embed = fetch("https://www.python.org/ftp/python/%s/python-%s-embed-amd64.zip" % (ver, ver),
                  CACHE / ("python-%s-embed-amd64.zip" % ver))
    req = urllib.request.Request("https://pypi.org/pypi/Pillow/json",
                                 headers={"User-Agent": "littleprince-launcher-build"})
    meta = json.load(urllib.request.urlopen(req, timeout=60, context=_ssl_ctx()))
    wheel = next((f for f in meta["urls"]
                  if f["filename"].endswith("-%s-%s-win_amd64.whl" % (tag, tag))), None)
    if wheel is None:
        sys.exit("no Pillow wheel for %s on PyPI" % tag)
    whl = fetch(wheel["url"], CACHE / wheel["filename"])
    if hashlib.sha256(whl.read_bytes()).hexdigest() != wheel["digests"]["sha256"]:
        whl.unlink()
        sys.exit("the Pillow wheel's checksum does not match PyPI - deleted, run again")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    zipfile.ZipFile(embed).extractall(dest)
    site = dest / "Lib" / "site-packages"
    site.mkdir(parents=True)
    zipfile.ZipFile(whl).extractall(site)
    pth = next(dest.glob("python*._pth"))
    lines = [ln for ln in pth.read_text().splitlines() if ln.strip()]
    if "Lib\\site-packages" not in lines:
        lines.insert(1, "Lib\\site-packages")
    pth.write_text("\n".join(lines) + "\n")
    print("bundled Python %s + %s" % (ver, wheel["filename"]))


def python_runtime_macos(dest):
    """Standalone relocatable Python 3.12 + Pillow for macOS (arm64 or x86_64)."""
    arch = "aarch64" if platform.machine() == "arm64" else "x86_64"
    whl_arch = "arm64" if arch == "aarch64" else "x86_64"
    req = urllib.request.Request(
        "https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest",
        headers={"User-Agent": "littleprince-launcher-build"},
    )
    rel = json.load(urllib.request.urlopen(req, timeout=60, context=_ssl_ctx()))
    suffix = "%s-apple-darwin-install_only_stripped.tar.gz" % arch
    asset = next((a for a in rel.get("assets", [])
                  if "cpython-3.12." in a["name"] and a["name"].endswith(suffix)), None)
    if asset is None:
        sys.exit("no python-build-standalone cpython-3.12 asset for %s" % arch)
    tarball = fetch(asset["browser_download_url"], CACHE / asset["name"])

    pypi_req = urllib.request.Request("https://pypi.org/pypi/Pillow/json",
                                      headers={"User-Agent": "littleprince-launcher-build"})
    meta = json.load(urllib.request.urlopen(pypi_req, timeout=60, context=_ssl_ctx()))
    wheel = next((
        f for f in meta["urls"]
        if "-cp312-cp312-macosx_" in f["filename"]
        and (f["filename"].endswith("_%s.whl" % whl_arch) or f["filename"].endswith("_universal2.whl"))
    ), None)
    if wheel is None:
        sys.exit("no macOS cp312 Pillow wheel for %s on PyPI" % whl_arch)
    whl = fetch(wheel["url"], CACHE / wheel["filename"])
    if hashlib.sha256(whl.read_bytes()).hexdigest() != wheel["digests"]["sha256"]:
        whl.unlink()
        sys.exit("the Pillow wheel's checksum does not match PyPI - deleted, run again")

    if dest.exists():
        shutil.rmtree(dest)
    tmp = dest.parent / "_py_unpack"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    with tarfile.open(tarball, "r:gz") as tf:
        tf.extractall(tmp)
    shutil.move(str(tmp / "python"), str(dest))
    shutil.rmtree(tmp, ignore_errors=True)

    site = dest / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    zipfile.ZipFile(whl).extractall(site)
    print("bundled macOS Python (%s) + %s" % (asset["name"], wheel["filename"]))


def build_mac_app_bundle(binary: Path, bundle_dir: Path):
    """Create Little Prince Launcher.app around the compiled Tauri binary."""
    contents = bundle_dir / "Contents"
    macos_dir = contents / "MacOS"
    res_dir = contents / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    target_bin = macos_dir / "littleprince-launcher"
    shutil.copy2(binary, target_bin)
    target_bin.chmod(target_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    icns = APP / "icons" / "icon.icns"
    if icns.is_file():
        shutil.copy2(icns, res_dir / "icon.icns")

    info = {
        "CFBundleName": "Little Prince Launcher",
        "CFBundleDisplayName": "Little Prince Launcher",
        "CFBundleIdentifier": "hk.littleprince.launcher",
        "CFBundleVersion": "1.2.0",
        "CFBundleShortVersionString": "1.2",
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "littleprince-launcher",
        "CFBundleIconFile": "icon.icns",
        "LSMinimumSystemVersion": "10.15",
        "NSHighResolutionCapable": True,
        "NSAppTransportSecurity": {
            "NSAllowsArbitraryLoads": True,
            "NSAllowsLocalNetworking": True,
        },
    }
    with (contents / "Info.plist").open("wb") as fh:
        plistlib.dump(info, fh)

    if os.path.isfile("/usr/bin/codesign"):
        subprocess.run(
            ["/usr/bin/codesign", "--force", "--deep", "-s", "-", str(bundle_dir)],
            check=False,
        )


def webview2_loader():
    found = sorted((APP / "target" / "release" / "build").glob("webview2-com-sys-*/out/x64/WebView2Loader.dll"),
                   key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


def tracked_and_runtime_files(is_mac):
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True)
    files = set(f for f in out.stdout.decode("utf-8").split("\0") if f)

    if is_mac:
        for extra in ("LittlePrinceLauncher.command",):
            if (REPO / extra).is_file():
                files.add(extra)
        mac_dir = REPO / "macos"
        if mac_dir.is_dir():
            for p in mac_dir.rglob("*"):
                rel = p.relative_to(REPO).as_posix()
                if "runtime/profile" in rel or "Chromium.app" in rel or "__pycache__" in rel:
                    continue
                if p.is_file() or p.is_symlink():
                    files.add(rel)

    skip_prefixes = SKIP_PREFIXES_COMMON + (() if is_mac else ("macos/",))
    skip_files = set(SKIP_FILES_COMMON)
    if is_mac:
        skip_files.add("Start.bat")
    else:
        skip_files.add("LittlePrinceLauncher.command")

    return sorted(
        f for f in files
        if not f.startswith(skip_prefixes) and f not in skip_files
    )


def copy_entry(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink():
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        os.symlink(os.readlink(src), dst)
    else:
        shutil.copy2(src, dst)


def main():
    is_mac = sys.platform == "darwin"
    default_zip = ("littleprince-launcher-macos.zip" if is_mac
                   else "littleprince-launcher.zip")

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "tools" / ".build"))
    ap.add_argument("--zip", default=default_zip)
    ap.add_argument("--skip-exe", action="store_true", help="reuse the last built binary")
    ap.add_argument("--skip-python", action="store_true", help="do not bundle a Python runtime")
    ap.add_argument("--guide", help="a GUIDE.md to put in the zip")
    a = ap.parse_args()

    bin_name = "littleprince-launcher" if is_mac else "littleprince-launcher.exe"
    exe = (APP / "target" / "release" / bin_name) if a.skip_exe else build_binary(is_mac)
    if not exe.is_file():
        sys.exit("missing binary: %s" % exe)

    out = Path(a.out)
    root = out / "littleprince-launcher"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    app = root / "app"

    top_files = ("README.md", "LittlePrinceLauncher.command") if is_mac else ("README.md",)
    for f in tracked_and_runtime_files(is_mac):
        target = (root if f in top_files else app) / f
        copy_entry(REPO / f, target)

    if is_mac:
        build_mac_app_bundle(exe, root / MAC_APP_NAME)
        cmd_file = root / "LittlePrinceLauncher.command"
        if cmd_file.is_file():
            cmd_file.chmod(cmd_file.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        if not a.skip_python:
            python_runtime_macos(app / "runtime" / "python")
    else:
        shutil.copy2(exe, root / EXE_NAME)
        loader = webview2_loader()
        if loader:
            shutil.copy2(loader, root / "WebView2Loader.dll")
        if not a.skip_python:
            python_runtime_windows(app / "runtime" / "python")

    if a.guide:
        shutil.copy2(a.guide, root / "GUIDE.md")

    zpath = out / a.zip
    if zpath.exists():
        zpath.unlink()
    if is_mac and os.path.isfile("/usr/bin/ditto"):
        subprocess.run(
            ["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(root), str(zpath)],
            check=True,
        )
    else:
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    z.write(p, Path("littleprince-launcher") / p.relative_to(root))

    data = zpath.read_bytes()
    print("%s  %.1f MB  sha256 %s" % (zpath, len(data) / 1e6, hashlib.sha256(data).hexdigest()))


if __name__ == "__main__":
    main()
