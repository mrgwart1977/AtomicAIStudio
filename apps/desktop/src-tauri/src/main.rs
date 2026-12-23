//! Atomic Dream Engine — Tauri shell.
//!
//! The Python/FastAPI backend runs as a managed sidecar: it is spawned
//! when the app starts, probed for readiness, and killed when the app
//! exits. The UI learns the sidecar's ephemeral port and per-launch
//! session token through the `get_backend_info` command only — nothing
//! is baked into the frontend bundle.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::Serialize;
use tauri::Manager;
use std::io::Read;
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

#[derive(Clone, Serialize)]
struct BackendInfo {
    port: u16,
    token: String,
}

/// Process-lifetime guard for the sidecar.
///
/// On Windows the child is assigned to an anonymous, per-instance Job
/// Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. When this process
/// exits for ANY reason — normal quit, crash, or `taskkill /F`, where
/// no Rust cleanup can run — the OS closes the last job handle and
/// terminates the child. The job is anonymous and holds only the child
/// we spawned, so unrelated backend processes are never affected.
///
/// On other platforms this is a no-op; normal `RunEvent::Exit` cleanup
/// and the shell's own child-reaping semantics apply.
#[cfg(windows)]
mod job_guard {
    use std::process::Child;
    use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, SetInformationJobObject,
        JobObjectExtendedLimitInformation, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::{
        OpenProcess, PROCESS_SET_QUOTA, PROCESS_TERMINATE,
    };

    /// Holds the job handle for the process lifetime; dropping it is
    /// what makes the OS reap the sidecar.
    pub struct JobGuard(HANDLE);

    // The handle is only ever closed in Drop; nothing else touches it.
    unsafe impl Send for JobGuard {}
    unsafe impl Sync for JobGuard {}

    impl JobGuard {
        pub fn new() -> Option<Self> {
            let job = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
            if job.is_null() {
                return None;
            }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION =
                unsafe { std::mem::zeroed() };
            info.BasicLimitInformation.LimitFlags =
                JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let ok = unsafe {
                SetInformationJobObject(
                    job,
                    JobObjectExtendedLimitInformation,
                    &info as *const _ as *const _,
                    std::mem::size_of_val(&info) as u32,
                )
            };
            if ok == 0 {
                unsafe { CloseHandle(job) };
                return None;
            }
            Some(Self(job))
        }

        /// Assign an already-spawned child. Errors are reported, not
        /// fatal — the Exit-event kill remains as a weaker fallback.
        pub fn assign(&self, child: &Child) -> Result<(), String> {
            let proc = unsafe {
                OpenProcess(
                    PROCESS_SET_QUOTA | PROCESS_TERMINATE,
                    0,
                    child.id(),
                )
            };
            if proc.is_null() {
                return Err(format!(
                    "OpenProcess({}) failed",
                    unsafe { GetLastError() }
                ));
            }
            let ok = unsafe { AssignProcessToJobObject(self.0, proc) };
            let err = unsafe { GetLastError() };
            unsafe { CloseHandle(proc) };
            if ok == 0 {
                return Err(format!("AssignProcessToJobObject failed ({err})"));
            }
            Ok(())
        }
    }

    impl Drop for JobGuard {
        fn drop(&mut self) {
            unsafe { CloseHandle(self.0) };
        }
    }
}

#[cfg(not(windows))]
mod job_guard {
    use std::process::Child;
    pub struct JobGuard;
    impl JobGuard {
        pub fn new() -> Option<Self> {
            Some(Self)
        }
        pub fn assign(&self, _child: &Child) -> Result<(), String> {
            Ok(())
        }
    }
}

struct SidecarState {
    info: BackendInfo,
    child: Mutex<Option<Child>>,
    /// Kept for the whole process lifetime; when the process dies the
    /// OS drops the job and kills the sidecar. Never touched otherwise.
    _job: Option<job_guard::JobGuard>,
}

fn pick_free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .expect("bind ephemeral port")
        .local_addr()
        .expect("local addr")
        .port()
}

/// Issue #9 — test-only env overrides are honored in debug builds
/// only. The packaged release binary ignores them, so a stale or
/// injected environment can never pin the sidecar token, select the
/// backend source tree, or choose the interpreter. `ATOMIC_DATA_DIR`
/// is deliberately NOT routed through this gate: the installed
/// acceptance harness sets it for staging isolation.
fn dev_env(name: &str) -> Option<String> {
    if cfg!(debug_assertions) {
        std::env::var(name).ok()
    } else {
        None
    }
}

/// Locate the backend sidecar. The frozen PyInstaller binary bundled
/// with the installer is authoritative; the dev venv / PATH Python are
/// only fallbacks for `cargo run` without bundled resources.
///
/// `stderr_log` is a well-known file the sidecar's stderr is redirected
/// into (issue #38): the GUI shell owns no console, so without it a
/// startup failure is invisible. A pipe would need a drain thread — a
/// file the backend never rotates is both simpler and survives a crash
/// before logging init.
fn backend_command(
    port: u16,
    token: &str,
    data_dir: &Path,
    stderr_log: &Path,
) -> Option<Command> {
    let stderr_target = std::fs::File::create(stderr_log).ok();
    // 1. Frozen backend binary (PyInstaller onedir, bundled as a resource).
    if let Ok(exe) = std::env::current_exe() {
        let bundled = exe
            .parent()
            .map(|p| p.join("backend").join("atomic-backend.exe"));
        if let Some(path) = bundled.filter(|p| p.exists()) {
            let mut cmd = Command::new(path);
            cmd.args([
                "--port",
                &port.to_string(),
                "--token",
                token,
                "--data-dir",
                &data_dir.to_string_lossy(),
            ])
            .stdout(Stdio::null());
            if let Some(f) = stderr_target {
                cmd.stderr(Stdio::from(f));
            }
            return Some(cmd);
        }
    }

    // 2. Development: run the Python module. ATOMIC_BACKEND_DIR can
    //    override (debug builds only); otherwise resolve relative to
    //    the crate directory.
    let backend_dir = dev_env("ATOMIC_BACKEND_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../backend"));
    if !backend_dir.join("app/main.py").exists() {
        return None;
    }
    // Interpreter resolution: explicit env override → project venv → PATH.
    // PATH alone is not enough — the system interpreter may lack FastAPI.
    let venv_py = backend_dir.join(".venv").join("Scripts").join("python.exe");
    let python = dev_env("ATOMIC_PYTHON")
        .map(PathBuf::from)
        .filter(|p| p.exists())
        .or_else(|| venv_py.exists().then_some(venv_py))
        .unwrap_or_else(|| PathBuf::from("python"));
    let mut cmd = Command::new(python);
    cmd.args([
        "-m",
        "app.main",
        "--port",
        &port.to_string(),
        "--token",
        token,
        "--data-dir",
        &data_dir.to_string_lossy(),
    ])
    .current_dir(&backend_dir)
    .env("PYTHONPATH", &backend_dir)
    .env("PYTHONUNBUFFERED", "1")
    .stdout(Stdio::null());
    if let Some(f) = stderr_target {
        cmd.stderr(Stdio::from(f));
    } else {
        cmd.stderr(Stdio::null());
    }
    Some(cmd)
}

/// Bounded tail of a file — never loads a whole log.
fn tail_text(path: &Path, max_bytes: u64) -> String {
    use std::io::Seek;
    let mut f = match std::fs::File::open(path) {
        Ok(f) => f,
        Err(_) => return String::new(),
    };
    let len = f.metadata().map(|m| m.len()).unwrap_or(0);
    if f.seek(std::io::SeekFrom::Start(len.saturating_sub(max_bytes))).is_err() {
        return String::new();
    }
    let mut buf = Vec::new();
    if f.read_to_end(&mut buf).is_err() {
        return String::new();
    }
    String::from_utf8_lossy(&buf).into_owned()
}

/// The failure classes the GUI must name (issue #38). Matching is a
/// substring check on exception names the backend emits to its log —
/// stable contract strings, not message text.
fn classify_startup_failure(detail: &str) -> &'static str {
    if detail.contains("DataDirLockError") {
        "Another Atomic Dream Engine instance is already running with \
         this data directory."
    } else if detail.contains("UnsupportedRevisionError") {
        "This database was created by a newer version — please update \
         the app."
    } else {
        "The backend could not start."
    }
}

/// Last non-empty line of a log tail, truncated — bounded detail for the
/// dialog without dumping a traceback into a message box.
fn last_detail_line(text: &str) -> Option<String> {
    text.lines()
        .rev()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .map(|l| l.chars().take(200).collect())
}

/// Minimal blocking error dialog for a fatal startup failure — the app
/// window does not exist yet, so a native message box is the only thing
/// the user can see. No-op off Windows.
#[cfg(windows)]
fn fatal_dialog(title: &str, message: &str) {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        MessageBoxW, MB_ICONERROR, MB_OK, MB_SYSTEMMODAL,
    };
    let to_wide = |s: &str| -> Vec<u16> {
        std::ffi::OsStr::new(s).encode_wide().chain(Some(0)).collect()
    };
    unsafe {
        MessageBoxW(
            std::ptr::null_mut(),
            to_wide(message).as_ptr(),
            to_wide(title).as_ptr(),
            MB_OK | MB_ICONERROR | MB_SYSTEMMODAL,
        );
    }
}

#[cfg(not(windows))]
fn fatal_dialog(_title: &str, _message: &str) {}

fn wait_for_backend(child: &mut Child, port: u16, timeout: Duration) -> Result<(), String> {
    let start = Instant::now();
    while start.elapsed() < timeout {
        // A backend that died during startup (e.g. data-dir lock held by
        // another instance) should fail fast instead of waiting out the
        // full timeout.
        if let Ok(Some(status)) = child.try_wait() {
            return Err(format!(
                "backend sidecar exited during startup ({status}) — see the \
                 data-dir logs; another instance may already be running"
            ));
        }
        if let Ok(mut stream) = TcpStream::connect(("127.0.0.1", port)) {
            // Probe /health — TCP accept alone does not mean uvicorn is serving.
            let req = b"GET /health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n";
            use std::io::Write;
            if stream.write_all(req).is_ok() {
                let mut buf = [0u8; 512];
                if let Ok(n) = stream.read(&mut buf) {
                    if n > 0 && String::from_utf8_lossy(&buf[..n]).contains("200") {
                        return Ok(());
                    }
                }
            }
        }
        std::thread::sleep(Duration::from_millis(150));
    }
    Err("backend sidecar did not become ready in time".into())
}

fn data_dir() -> PathBuf {
    // The "AtomicAIStudio" directory name predates the Atomic Dream Engine
    // rebrand and is intentionally retained: renaming it would orphan the
    // existing database, models, runtimes, and content-addressed assets.
    // The Tauri bundle identifier does NOT drive this path.
    std::env::var("ATOMIC_DATA_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| {
            std::env::var("LOCALAPPDATA")
                .map(|p| PathBuf::from(p).join("AtomicAIStudio"))
                .unwrap_or_else(|_| PathBuf::from("data"))
        })
}

#[tauri::command]
fn get_backend_info(state: tauri::State<'_, SidecarState>) -> BackendInfo {
    state.info.clone()
}

/// The sidecar session token: `ATOMIC_SIDECAR_TOKEN` in debug builds
/// only (issue #9); every other launch — including all packaged
/// builds — generates a fresh per-launch UUID.
fn sidecar_token() -> String {
    dev_env("ATOMIC_SIDECAR_TOKEN")
        .filter(|t| t.len() >= 8)
        .unwrap_or_else(|| uuid::Uuid::new_v4().to_string())
}

fn main() {
    // ATOMIC_SIDECAR_TOKEN lets integration tests drive the API
    // directly (debug builds only); every other launch — including
    // all packaged builds — generates a fresh per-launch UUID.
    let token = sidecar_token();
    let port = pick_free_port();
    let dir = data_dir();
    std::fs::create_dir_all(&dir).ok();
    let logs_dir = dir.join("logs");
    std::fs::create_dir_all(&logs_dir).ok();
    let stderr_log = logs_dir.join("sidecar-stderr.log");

    let mut cmd = backend_command(port, &token, &dir, &stderr_log).unwrap_or_else(|| {
        eprintln!("[atomic] backend not found (no packaged binary, no dev source)");
        std::process::exit(2);
    });
    let mut child = cmd.spawn().expect("spawn backend sidecar");

    // Assign immediately — before readiness — so a crash during or
    // after startup still lets the OS reap the child. Failure to
    // assign degrades to Exit-event cleanup only.
    let job = job_guard::JobGuard::new();
    if let Some(g) = &job {
        if let Err(e) = g.assign(&child) {
            eprintln!("[atomic] sidecar job assignment failed: {e} \
                       (falling back to Exit-event cleanup)");
        }
    }

    if let Err(e) = wait_for_backend(&mut child, port, Duration::from_secs(30)) {
        eprintln!("[atomic] {e}");
        // Clean up the half-started child rather than orphaning it.
        let mut c = child;
        let _ = c.kill();
        // Name the failure class for the user (issue #38) — the GUI shell
        // has no console, so without a dialog a dead backend is invisible.
        // Detail is bounded tails of the captured stderr + backend log;
        // the message shows a classified sentence, one bounded detail
        // line, and the log path — never raw output.
        let stderr_tail = tail_text(&stderr_log, 64 * 1024);
        let backend_tail = tail_text(&logs_dir.join("atomic-backend.log"), 64 * 1024);
        let detail = format!("{stderr_tail}\n{backend_tail}");
        let mut msg = String::from(classify_startup_failure(&detail));
        if let Some(line) = last_detail_line(&stderr_tail)
            .or_else(|| last_detail_line(&backend_tail))
        {
            msg.push_str("\n\n");
            msg.push_str(&line);
        }
        msg.push_str(&format!(
            "\n\nDetails: {}",
            logs_dir.join("atomic-backend.log").display()
        ));
        fatal_dialog("Atomic Dream Engine — startup failed", &msg);
        std::process::exit(3);
    }

    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(SidecarState {
            info: BackendInfo {
                port,
                token: token.clone(),
            },
            child: Mutex::new(Some(child)),
            _job: job,
        })
        .invoke_handler(tauri::generate_handler![get_backend_info])
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            if let tauri::RunEvent::Exit = event {
                let state = app_handle.state::<SidecarState>();
                let child_opt = { state.child.lock().unwrap().take() };
                if let Some(mut child) = child_opt {
                    let _ = child.kill();
                    let _ = child.wait();
                }
            }
        });
}

#[cfg(test)]
mod tests {
    //! Issue #38 — startup-failure classification + bounded diagnostics.
    use super::*;

    #[test]
    fn classify_data_dir_lock() {
        let detail = "Traceback...\napp.domain.instance_lock.DataDirLockError: \
                      data directory is locked by another instance\n";
        assert!(classify_startup_failure(detail).contains("already running"));
    }

    #[test]
    fn classify_unsupported_revision() {
        let detail = "app.main.UnsupportedRevisionError: database revision 99 \
                      is newer than this app supports\n";
        assert!(classify_startup_failure(detail).contains("newer version"));
    }

    #[test]
    fn classify_generic() {
        assert_eq!(classify_startup_failure("random noise"),
                   "The backend could not start.");
        assert_eq!(classify_startup_failure(""),
                   "The backend could not start.");
    }

    #[test]
    fn last_detail_line_picks_final_nonempty() {
        let tail = "line one\n\n  \nfinal detail here\n\n";
        assert_eq!(last_detail_line(tail).as_deref(), Some("final detail here"));
        assert_eq!(last_detail_line(""), None);
        assert_eq!(last_detail_line("  \n\n"), None);
    }

    #[test]
    fn last_detail_line_is_bounded() {
        let tail = format!("{}\n", "x".repeat(500));
        assert_eq!(last_detail_line(&tail).unwrap().chars().count(), 200);
    }

    #[test]
    fn sidecar_token_env_gate_matches_build_mode() {
        // Mode-aware: `cargo test` (debug) must honor the pin;
        // `cargo test --release` must ignore it and mint a UUID —
        // the runtime enforcement half of the issue #9 decision.
        let key = "ATOMIC_SIDECAR_TOKEN_TEST_9A";
        std::env::set_var(key, "tokentest-pin-42");
        if cfg!(debug_assertions) {
            assert_eq!(dev_env(key).as_deref(), Some("tokentest-pin-42"));
        } else {
            assert_eq!(dev_env(key), None);
        }
        std::env::remove_var(key);
        assert_eq!(dev_env(key), None);
        std::env::set_var("ATOMIC_SIDECAR_TOKEN", "tokentest-pin-42");
        let pinned = sidecar_token();
        std::env::remove_var("ATOMIC_SIDECAR_TOKEN");
        if cfg!(debug_assertions) {
            assert_eq!(pinned, "tokentest-pin-42");
        } else {
            assert_ne!(pinned, "tokentest-pin-42");
            assert_eq!(pinned.len(), 36);
        }
        let fresh = sidecar_token();
        assert_eq!(fresh.len(), 36);
        assert_ne!(fresh, "tokentest-pin-42");
    }

    #[test]
    fn sidecar_token_rejects_short_values() {
        // len < 8 is filtered even in debug — "dev" must not pin it.
        std::env::set_var("ATOMIC_SIDECAR_TOKEN", "dev");
        let t = sidecar_token();
        std::env::remove_var("ATOMIC_SIDECAR_TOKEN");
        assert_ne!(t, "dev");
        assert_eq!(t.len(), 36);
    }

    #[test]
    fn backend_env_overrides_match_build_mode() {
        // ATOMIC_BACKEND_DIR + ATOMIC_PYTHON select the backend source
        // tree and interpreter in debug builds only. In release the
        // crate-relative default is used regardless of the env.
        let alt = std::env::temp_dir()
            .join(format!("atomic-alt-bend-{}", std::process::id()));
        std::fs::create_dir_all(alt.join("app")).unwrap();
        std::fs::write(alt.join("app").join("main.py"), "").unwrap();
        let fake_py = alt.join("fake-python.exe");
        std::fs::write(&fake_py, "").unwrap();
        std::env::set_var("ATOMIC_BACKEND_DIR", &alt);
        std::env::set_var("ATOMIC_PYTHON", &fake_py);
        let log = alt.join("stderr.log");
        let cmd = backend_command(1, "t", Path::new("."), &log)
            .expect("repo backend must resolve");
        let program = cmd.get_program().to_string_lossy().to_string();
        if cfg!(debug_assertions) {
            assert_eq!(cmd.get_current_dir().unwrap(), &alt);
            assert_eq!(program, fake_py.to_string_lossy());
        } else {
            let default_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("../../../backend");
            assert_eq!(cmd.get_current_dir().unwrap(), &default_dir);
            assert_ne!(program, fake_py.to_string_lossy());
        }
        std::env::remove_var("ATOMIC_BACKEND_DIR");
        std::env::remove_var("ATOMIC_PYTHON");
        let _ = std::fs::remove_dir_all(&alt);
    }

    #[test]
    fn data_dir_override_honored_in_both_modes() {
        // ATOMIC_DATA_DIR is intentionally NOT gated (issue #9): the
        // installed acceptance harness sets it for staging isolation.
        // It selects a data location — never code or credentials.
        let dir = std::env::temp_dir()
            .join(format!("atomic-ddir-{}", std::process::id()));
        std::env::set_var("ATOMIC_DATA_DIR", &dir);
        assert_eq!(data_dir(), dir);
        std::env::remove_var("ATOMIC_DATA_DIR");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn tail_text_bounded_and_missing_ok() {
        let dir = std::env::temp_dir().join(format!(
            "atomic-tail-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let f = dir.join("t.log");
        let payload = "a".repeat(3000);
        std::fs::write(&f, &payload).unwrap();
        let tail = tail_text(&f, 1024);
        assert_eq!(tail.len(), 1024);
        assert!(tail.chars().all(|c| c == 'a'));
        assert_eq!(tail_text(&dir.join("missing.log"), 1024), "");
        std::fs::remove_dir_all(&dir).ok();
    }
}
