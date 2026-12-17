// Little Prince Launcher - native window (Windows & macOS).
//
// Everything the launcher does (game servers, hosts redirect on Windows, HTTP
// Flash proxy on macOS, downloads, Flash runtime) lives in the Python package
// beside this binary; this program:
//   1. on Windows, asks for administrator rights (for hosts redirect & port 80);
//      macOS needs no elevation or /etc/hosts changes;
//   2. starts Python running app/launcher_web.py on a free localhost port;
//   3. opens that UI in a native WebView window (WebView2 / WKWebView); and
//   4. stops the Python servers cleanly when the window closes (with a Windows
//      Job Object + stdin pipe watchdog on Unix so servers never outlive us).
#![cfg_attr(windows, windows_subsystem = "windows")]

use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent};

#[cfg(windows)]
use std::ffi::OsStr;
#[cfg(windows)]
use std::os::windows::ffi::OsStrExt;
#[cfg(windows)]
use std::os::windows::io::AsRawHandle;
#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
use windows_sys::Win32::Graphics::Dwm::DwmSetWindowAttribute;
#[cfg(windows)]
use windows_sys::Win32::Storage::FileSystem::QueryDosDeviceW;
#[cfg(windows)]
use windows_sys::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
    SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
#[cfg(windows)]
use windows_sys::Win32::UI::Shell::{IsUserAnAdmin, ShellExecuteW};
#[cfg(windows)]
use windows_sys::Win32::UI::WindowsAndMessaging::{MessageBoxW, MB_ICONERROR, SW_SHOWNORMAL};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const TITLE: &str = "Little Prince Launcher";

#[cfg(windows)]
fn wide(s: &OsStr) -> Vec<u16> {
    s.encode_wide().chain(std::iter::once(0)).collect()
}

/// Trace startup diagnostics to the platform temp folder.
fn trace(msg: &str) {
    let path = std::env::temp_dir().join("littleprince-launcher.log");
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(f, "{}", msg);
    }
}

#[cfg(windows)]
fn error_box(text: &str) {
    trace(text);
    let t = wide(OsStr::new(text));
    let c = wide(OsStr::new(TITLE));
    unsafe { MessageBoxW(std::ptr::null_mut(), t.as_ptr(), c.as_ptr(), MB_ICONERROR) };
}

#[cfg(not(windows))]
fn error_box(text: &str) {
    trace(text);
    eprintln!("{}: {}", TITLE, text);
    #[cfg(target_os = "macos")]
    {
        let script = "on run argv\ndisplay alert \"Little Prince Launcher\" message (item 1 of argv) as critical\nend run";
        let _ = Command::new("/usr/bin/osascript")
            .arg("-e")
            .arg(script)
            .arg("--")
            .arg(text)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
}

#[cfg(windows)]
fn real_path(path: &Path) -> PathBuf {
    let s = path.to_string_lossy().to_string();
    let b = s.as_bytes();
    if b.len() < 3 || b[1] != b':' {
        return path.to_path_buf();
    }
    let drive = wide(OsStr::new(&s[..2]));
    let mut buf = vec![0u16; 1024];
    let n = unsafe { QueryDosDeviceW(drive.as_ptr(), buf.as_mut_ptr(), buf.len() as u32) };
    if n > 0 {
        let end = buf.iter().position(|&c| c == 0).unwrap_or(0);
        let target = String::from_utf16_lossy(&buf[..end]);
        if let Some(rest) = target.strip_prefix("\\??\\") {
            return PathBuf::from(format!("{}\\{}", rest.trim_end_matches('\\'), &s[3..]));
        }
    }
    path.to_path_buf()
}

#[cfg(windows)]
fn relaunch_elevated(args: &[String]) -> bool {
    let exe = match std::env::current_exe() {
        Ok(p) => real_path(&p),
        Err(_) => return false,
    };
    let dir = exe.parent().map(Path::to_path_buf).unwrap_or_default();
    let mut params: Vec<String> = args.iter().map(|a| format!("\"{}\"", a)).collect();
    params.push("--elevated".into());
    let verb = wide(OsStr::new("runas"));
    let file = wide(exe.as_os_str());
    let par = wide(OsStr::new(&params.join(" ")));
    let cwd = wide(dir.as_os_str());
    let rc = unsafe {
        ShellExecuteW(
            std::ptr::null_mut(),
            verb.as_ptr(),
            file.as_ptr(),
            par.as_ptr(),
            cwd.as_ptr(),
            SW_SHOWNORMAL,
        )
    };
    rc as isize > 32
}

#[cfg(windows)]
fn color_title_bar(hwnd: *mut std::ffi::c_void) {
    const BORDER: u32 = 34;
    const CAPTION: u32 = 35;
    const TEXT: u32 = 36;
    let sky: u32 = 0x00F0_B04F; // #4fb0f0 as 0x00BBGGRR
    let white: u32 = 0x00FF_FFFF;
    for (attr, value) in [(CAPTION, sky), (BORDER, sky), (TEXT, white)] {
        unsafe {
            DwmSetWindowAttribute(hwnd, attr, &value as *const u32 as *const _, 4);
        }
    }
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(48765)
}

fn home() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_path_buf))
        .unwrap_or_else(|| PathBuf::from("."))
}

/// Locate the Python package folder containing `launcher_web.py`.
/// Supports:
///   - `app/` beside the executable (Windows release)
///   - `app/` beside `Little Prince Launcher.app` (macOS release)
///   - `Contents/Resources/app` inside a macOS `.app` bundle
///   - repo root when running `cargo run` from `launcher-app/`
fn package(exe_dir: &Path) -> PathBuf {
    let mut candidates = vec![exe_dir.join("app"), exe_dir.to_path_buf()];

    // macOS .app bundle: <folder>/Little Prince Launcher.app/Contents/MacOS
    if let Some(contents) = exe_dir.parent() {
        if contents.file_name().and_then(|n| n.to_str()) == Some("Contents") {
            if let Some(bundle) = contents.parent() {
                if let Some(outer) = bundle.parent() {
                    candidates.push(outer.join("app"));
                    candidates.push(outer.to_path_buf());
                }
            }
            candidates.push(contents.join("Resources").join("app"));
            candidates.push(contents.join("Resources"));
        }
    }

    // Source checkout: <repo>/launcher-app/target/{debug,release}
    if let Some(repo) = exe_dir.parent().and_then(Path::parent).and_then(Path::parent) {
        candidates.push(repo.to_path_buf());
    }

    for cand in candidates {
        if cand.join("launcher_web.py").is_file() {
            return cand;
        }
    }
    exe_dir.join("app")
}

#[cfg(windows)]
fn python(pkg: &Path) -> PathBuf {
    let bundled = pkg.join("runtime").join("python").join("pythonw.exe");
    if bundled.is_file() {
        bundled
    } else {
        PathBuf::from("pythonw.exe")
    }
}

#[cfg(not(windows))]
fn python(pkg: &Path) -> PathBuf {
    let bundled = pkg.join("runtime").join("python").join("bin").join("python3");
    if bundled.is_file() {
        return bundled;
    }
    let candidates = [
        "/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        "/usr/bin/python3",
    ];
    for cand in candidates {
        let p = Path::new(cand);
        if p.is_file() {
            if let Ok(st) = Command::new(p)
                .args(["-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)"])
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status()
            {
                if st.success() {
                    return p.to_path_buf();
                }
            }
        }
    }
    PathBuf::from("python3")
}

#[cfg(windows)]
fn kill_with_us(child: &Child) {
    unsafe {
        let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if job.is_null() {
            return;
        }
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as *const _,
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        );
        AssignProcessToJobObject(job, child.as_raw_handle() as _);
    }
}

#[cfg(not(windows))]
fn kill_with_us(_child: &Child) {
    // Handled via piped stdin + `--watch-stdin` in launcher_web.py.
}

fn shutdown(port: u16, child: &Arc<Mutex<Option<Child>>>) {
    let mut guard = match child.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    };
    let Some(mut c) = guard.take() else {
        return;
    };
    if let Ok(mut s) = TcpStream::connect_timeout(
        &([127, 0, 0, 1], port).into(),
        Duration::from_millis(800),
    ) {
        let _ = s.set_read_timeout(Some(Duration::from_secs(5)));
        let _ = s.write_all(
            b"POST /api/quit HTTP/1.0\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n",
        );
        let mut sink = Vec::new();
        let _ = s.read_to_end(&mut sink);
    }
    drop(c.stdin.take());
    let deadline = Instant::now() + Duration::from_secs(6);
    while Instant::now() < deadline {
        if let Ok(Some(_)) = c.try_wait() {
            return;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    let _ = c.kill();
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    trace(&format!("--- start {:?} args {:?}", std::env::current_exe().ok(), args));

    #[cfg(windows)]
    {
        let elevated = unsafe { IsUserAnAdmin() } != 0;
        if !elevated
            && !args.iter().any(|a| a == "--elevated" || a == "--no-elevate")
            && relaunch_elevated(&args)
        {
            return;
        }
    }

    let pkg = package(&home());
    let script = pkg.join("launcher_web.py");
    trace(&format!("pkg {} script exists {}", pkg.display(), script.is_file()));
    if !script.is_file() {
        error_box(&format!(
            "launcher_web.py is missing from\n{}\n\nKeep the app folder beside the launcher, not moved out by itself.",
            pkg.display()
        ));
        return;
    }

    let port = free_port();
    let py = python(&pkg);
    trace(&format!("python chosen: {}", py.display()));
    let mut cmd = Command::new(&py);
    cmd.arg(&script)
        .arg("--ui-port")
        .arg(port.to_string())
        .arg("--watch-stdin")
        .args(args.iter().filter(|a| a.as_str() != "--elevated"))
        .current_dir(&pkg)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            error_box(&format!(
                "Could not start Python ({}: {}).\n\nInstall Python 3 from python.org or check runtime/python in\n{}",
                py.display(),
                e,
                pkg.display()
            ));
            return;
        }
    };
    trace(&format!("python started, pid {} port {}", child.id(), port));
    kill_with_us(&child);
    let child = Arc::new(Mutex::new(Some(child)));

    let app = tauri::Builder::default()
        .setup(move |app| {
            let window = WebviewWindowBuilder::new(
                app,
                "main",
                WebviewUrl::App("index.html".into()),
            )
            .title(TITLE)
            .inner_size(1200.0, 700.0)
            .resizable(false)
            .maximizable(false)
            .center()
            .initialization_script(&format!("window.__LP_PORT = {};", port))
            .build()?;

            #[cfg(windows)]
            if let Ok(hwnd) = window.hwnd() {
                color_title_bar(hwnd.0 as _);
            }

            let handle = window.app_handle().clone();
            window.on_window_event(move |event| {
                if let WindowEvent::CloseRequested { .. } = event {
                    handle.exit(0);
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!());

    let app = match app {
        Ok(a) => a,
        Err(e) => {
            error_box(&format!("Could not open the launcher window: {}", e));
            shutdown(port, &child);
            return;
        }
    };
    trace("window built");

    let for_exit = child.clone();
    app.run(move |_handle, event| {
        if let RunEvent::Exit = event {
            shutdown(port, &for_exit);
        }
    });
}
