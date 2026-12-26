// Alkes macros — Tauri backend.
//
// Safety invariants (not settings):
//   - Target identity is {exe (lowercased Win32 path), window class, title hint}.
//     We NEVER persist a raw PID or HWND: both are recycled/reused.
//   - Input delivery is foreground-gated on the Python runner side; the UI
//     only ever lists and selects visible top-level windows.

use serde::Serialize;
use tauri::Manager;

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
pub struct WindowInfo {
    pub hwnd: u64,
    pub pid: u32,
    pub title: String,
    pub exe: String,
    pub class: String,
    pub visible: bool,
}

// Windows target-picker. Enumeration + per-window identity:
//   EnumWindows (visible top-level) → GetWindowTextW / GetClassNameW
//   → GetWindowThreadProcessId → OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)
//   → QueryFullProcessImageNameW. The exe path is lowercased for the composite
//   identity; PID is only a transient runtime field, never persisted.
#[cfg(windows)]
fn windows_picker() -> Vec<WindowInfo> {
    use windows::Win32::Foundation::{BOOL, HWND, LPARAM};
    use windows::Win32::System::Threading::{
        OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_FORMAT, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetClassNameW, GetWindowThreadProcessId, GetWindowTextW, IsWindowVisible,
    };
    use windows::core::PWSTR;

    unsafe fn query_exe(pid: u32) -> String {
        match OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
            Ok(h) => {
                let mut buf = [0u16; 4096];
                let mut len = buf.len() as u32;
                match QueryFullProcessImageNameW(
                    h,
                    PROCESS_NAME_FORMAT(0),
                    PWSTR(buf.as_mut_ptr()),
                    &mut len,
                ) {
                    Ok(_) => String::from_utf16_lossy(&buf[..len as usize]).to_lowercase(),
                    Err(_) => String::from("unknown"),
                }
            }
            Err(_) => String::from("unknown"),
        }
    }

    let mut out: Vec<WindowInfo> = Vec::new();

    unsafe extern "system" fn cb(hwnd: HWND, lparam: LPARAM) -> BOOL {
        let v = lparam.0 as *mut Vec<WindowInfo>;
        if IsWindowVisible(hwnd).as_bool() {
            let pid = GetWindowThreadProcessId(hwnd, None);
            let mut cls = [0u16; 512];
            let cls_len = GetClassNameW(hwnd, &mut cls) as usize;
            let mut ttl = [0u16; 512];
            let ttl_len = GetWindowTextW(hwnd, &mut ttl) as usize;
            let info = WindowInfo {
                hwnd: hwnd.0 as u64,
                pid,
                title: String::from_utf16_lossy(&ttl[..ttl_len]).to_string(),
                exe: query_exe(pid),
                class: String::from_utf16_lossy(&cls[..cls_len]).to_string(),
                visible: true,
            };
            (*v).push(info);
        }
        BOOL(1) // continue enumeration
    }

    let _ = unsafe { EnumWindows(Some(cb), LPARAM(&mut out as *mut _ as isize)) };
    out
}

#[cfg(not(windows))]
fn windows_picker() -> Vec<WindowInfo> {
    Vec::new()
}

/// List visible top-level windows for the target picker.
#[tauri::command]
fn list_windows() -> Vec<WindowInfo> {
    windows_picker()
}

/// Spawn the Python runner with the macro payload on stdin.
#[tauri::command]
fn run_macro(app: tauri::AppHandle, payload: serde_json::Value) -> Result<String, String> {
    let json = serde_json::to_string(&payload).map_err(|e| e.to_string())?;

    // Tauri bundling puts resources in resource_dir()
    let resource_path = app.path().resource_dir().map_err(|e| e.to_string())?.join("runner");
    let runner = resource_path.join("alkes_runner.py");
    let python = resource_path.join("python-embed/python.exe");

    if !runner.exists() {
        return Err(format!("runner not found at: {}", runner.display()));
    }
    if !python.exists() {
        return Err(format!("python executable not found at: {}", python.display()));
    }

    let mut child = std::process::Command::new(python)
        .arg("-I")
        .arg(&runner)
        .arg("-")
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|e| format!("python spawn failed: {e}"))?;
    {
        use std::io::Write;
        let stdin = child.stdin.as_mut().ok_or("no stdin")?;
        stdin.write_all(json.as_bytes()).map_err(|e| e.to_string())?;
    }
    let out = child.wait_with_output().map_err(|e| e.to_string())?;
    let stdout = String::from_utf8_lossy(&out.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
    if out.status.success() {
        Ok(if stdout.is_empty() { "OK".into() } else { stdout })
    } else {
        Err(if !stderr.is_empty() { stderr } else { stdout })
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![list_windows, run_macro])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
