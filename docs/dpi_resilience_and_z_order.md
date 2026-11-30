# Per-Monitor DPI v2, Resilience & Win32 Z-Order Management (`v0.4.1`)

This engineering note documents the production hardening updates implemented across **Rust (`actuator_core`)** and **Python (`mcp_daemon`)**, end-to-end desktop test results, and known Windows OS edge cases.

---

## 1. Architectural Fixes & Environmental Hardening

### 1.1. Per-Monitor DPI v2 Coordinate Precision (125% OS Scaling)
- **Symptom:** Under 125% Windows display scaling, clicks computed over a `1920x1080` capture frame drifted off target (missing browser confirmation dialogs).
- **Root Cause:** Without explicit Per-Monitor v2 awareness, Win32 metrics and mouse injection calls underwent DWM DPI virtualization.
- **Resolution:**
  - Enabled `"Win32_UI_HiDpi"` in `actuator_core/Cargo.toml`.
  - Invoked `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)` both on module initialization and inside `ensure_input_desktop`.
  - **Result:** Verified $1:1$ pixel fidelity via `GetCursorPos` (`Requested: (1234, 678) -> Actual: (1234, 678)`) and exact hit accuracy at `(0.628, 0.824) -> (1206, 890)` during browser settings modal confirmation.

### 1.2. Z-Order Collisions & Window Focus Management (`manage_window`)
- **Symptom:** Switching between overlapping desktop apps (e.g., Browser and Notepad) via taskbar clicks or `Alt+Tab` triggered taskbar hover previews or left foreground focus occluded.
- **Resolution:**
  - Implemented `focus_window` in Rust using `EnumWindows`, `IsWindowVisible`, and `GetWindowTextW`.
  - On match, executes:
    1. `ShowWindow(hwnd, SW_RESTORE)` (unminimizes if collapsed);
    2. `ShowWindow(hwnd, SW_MAXIMIZE)` (maximizes cleanly within the active work area);
    3. `focus_guard(hwnd)` (`AttachThreadInput` + `SetForegroundWindow`) to bypass Windows Foreground Lock Timeout restrictions.
  - Exposed as the **`manage_window`** MCP tool requiring specific active tab/document title substrings rather than generic browser names.

### 1.3. Function Keys (`F1`–`F12`) & `Delete` Key Support
- **Symptom:** `execute_hotkey(["alt", "f4"])` initially failed with `Unknown key: f4`.
- **Resolution:** Added native mappings for `F1`–`F12` (`Key::F1`..`Key::F12`) and `delete`/`del` (`Key::Delete`) in Rust `parse_key`, validating deterministic `Alt+F4` shutdown across desktop applications.

### 1.4. Five-Layer Environmental Resilience
1. **Physical Input Isolation (`InputBlockGuard`):** RAII struct in Rust invoking `BlockInput(true)` before `enigo` actuation and guaranteeing `BlockInput(false)` in `Drop`, preventing stray user mouse/keyboard motion from corrupting agent actions.
2. **Multi-Monitor Virtual Desktop Mapping (`VirtualScreen`):** Switched from primary-only `SM_CXSCREEN`/`SM_CYSCREEN` to `SM_XVIRTUALSCREEN`, `SM_YVIRTUALSCREEN`, `SM_CXVIRTUALSCREEN`, and `SM_CYVIRTUALSCREEN` across GDI capture and pointer mapping.
3. **Sleep & Display Idle Prevention:** Invokes `SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)` upon `actuator_core` initialization.
4. **Windows Toast Notification Suppression (`set_focus_assist`):** Sets `NOC_GLOBAL_SETTING_TOASTS_LEVEL = 2` via `winreg` while the MCP daemon runs, automatically restoring the previous registry state via `atexit`.
5. **Asynchronous CPU Cooldown (`apply_cpu_cooldown`):** Enforces `MIN_TOOL_COOLDOWN = 1.2s` across all 8 MCP tools via `asyncio.sleep`, preventing sustained thermal throttling in long sessions.

---

## 2. End-to-End Desktop Validation Summary

| E2E Scenario | Workflow Verified | Outcome |
| :--- | :--- | :---: |
| **1. Browser Settings Modal Confirmation (125% DPI)** | Open browser settings modal, click primary trigger at `(0.088, 0.302)` and confirm modal action at `(0.628, 0.824)` | **100% Passed** |
| **2. Cross-App Research Workflow** | Open Chrome, navigate, copy active URL (`Ctrl+L`, `Ctrl+C`), switch to Notepad, paste notes, and exit | **100% Passed** |
| **3. Z-Order Switching (`manage_window`)** | Switch dynamically between overlapping browser tab and Notepad via `manage_window(title_substring)`, type text, and close cleanly with `Alt+F4` | **100% Passed** |

---

## 3. Known Windows OS Edge Cases & Future Roadmap (`v0.5.0`)

1. **Background Browser Tabs:** Win32 `GetWindowTextW` exposes only the **active tab** title per browser `HWND`. Future work can integrate **Windows UI Automation (`IUIAutomation`)** or CDP tab enumeration.
2. **UIPI & Elevated / UAC Windows:** Standard-privilege daemons cannot inject `SendInput` or `BlockInput` into elevated Administrator windows or Secure Desktop UAC prompts (requires running the host with matching elevation).
3. **Non-ASCII Accented Input on Remote Canvases:** `enigo::text()` emits `KEYEVENTF_UNICODE` packets, which certain WebGL/VNC remote consoles strip; adding an optional `use_clipboard: bool` paste mode is planned.
4. **Non-Maximizable Fixed Dialogs:** Checking `(GetWindowLongW(hwnd, GWL_STYLE) & WS_MAXIMIZEBOX)` before `SW_MAXIMIZE` or adding `maximize: bool = True` to `manage_window` avoids resizing fixed utility dialogs.
