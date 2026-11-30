# System Architecture & Root Cause Analysis (RCA)

This document details the four-phase implementation architecture, end-to-end validation metrics, and Win32 Root Cause Analyses resolved while building the hybrid **Rust (`actuator_core`) + Python (`mcp_daemon`)** Model Context Protocol orchestrator.

---

## 1. Executive Overview

The orchestrator implements an autonomous desktop closed-loop agent cycle:

$$\text{Perception (Screenshot)} \longrightarrow \text{Reasoning (LLM / MCP)} \longrightarrow \text{Actuation (Rust OS Input)} \longrightarrow \text{Visual Feedback}$$

Built and validated on Windows 11 with **Cargo/Rustc** (`actuator_core` via `PyO3` + `abi3-py310`) and **Python 3.10+** (`mcp_daemon` on the MCP 2.x `stdio` SDK), the system handles end-to-end desktop workflows (application launch, typing, coordinate targeting, and deterministic window teardown) with automated visual verification.

---

## 2. Implementation Phases

```mermaid
flowchart TD
    subgraph Phase1["Phase 1: Environment & Project Setup"]
        A1["Git Repository"] --> A2["actuator_core: Rust Crate"]
        A2 --> A3["mcp_daemon: Python venv & MCP SDK 2.x"]
    end

    subgraph Phase2["Phase 2: Native Rust Actuator"]
        B1["Win32 GDI Capture + JPEG/PNG"] --> B2["OS Input Emulation: enigo"]
        B2 --> B3["PyO3 & Maturin: C-ABI / abi3 Extension"]
    end

    subgraph Phase3["Phase 3: MCP Daemon Server"]
        C1["MCPServer stdio Transport"] --> C2["Register Normalized Tools"]
        C2 --> C3["Closed-Loop Visual Feedback"]
    end

    subgraph Phase4["Phase 4: End-to-End Validation"]
        D1["test_actuator.py Passing"] --> D2["MCP Host Integration"]
        D2 --> D3["Live Desktop E2E Automation"]
    end

    Phase1 --> Phase2 --> Phase3 --> Phase4
```

### Phase Breakdown
1. **Project Setup:** Isolated Python virtual environment (`mcp>=1.0.0`, `maturin>=1.5.0`, `pydantic>=2.0.0`, `Pillow>=10.0.0`, `numpy>=1.26.0`) and Cargo manifest targeting `abi3-py310`.
2. **Low-Level Rust Actuator (`actuator_core/src/lib.rs`):**
   - Direct in-memory screen capture using Win32 GDI (`CreateCompatibleDC`, `CreateCompatibleBitmap`, `BitBlt`, `GetDIBits`), avoiding disk I/O latency.
   - On-demand JPEG/PNG compression via the `image` crate and Base64 serialization.
   - Input emulation via `enigo` (`mouse_move`, `click_at`, `type_text`, `hotkey`, `press_key`, `scroll`).
3. **MCP Server Daemon (`mcp_daemon/server.py`):**
   - Exposes `capture_screen`, `execute_click`, `execute_type`, `execute_press_key`, `execute_hotkey`, `execute_scroll`, `execute_move`, and `manage_window` over `stdio`.
   - Applies adaptive post-action stabilization delays (`delay_ms`) and returns synchronized JSON metadata + optimized `ImageContent`.
4. **End-to-End Verification:** Validated via `test_actuator.py` and live desktop application control (Notepad launch, text entry, hit-test close button accuracy, and clean discard).

---

## 3. Baseline Integration Metrics

| Operation / Metric | Observed Value | Assessment |
| :--- | :--- | :--- |
| **Raw GDI Screen Capture Time** | ~18 ms to 35 ms | Sub-frame capture latency |
| **Initial JPEG Payload (`quality=75`)** | ~110 KB to 180 KB | Reduced further to `49.93 KB` in optimization pass |
| **Virtual vs. Physical Resolution** | `1536x864` (virtualized) / `1920x1080` (physical) | Resolved to strict `1920x1080` via DPI Awareness |
| **Desktop E2E Workflow (Notepad)** | 100% steps completed | Clean end-to-end execution |
| **Window Close Hit-Test Accuracy** | `WM_NCHITTEST -> HTCLOSE (20)` | Exact bounding-box click alignment |

---

## 4. Root Cause Analyses (RCA) & Engineering Resolutions

```mermaid
flowchart LR
    F1["Error 0x80070006<br/>Invalid Capture Handle"] --> D1["Cause: Sandboxed Agent<br/>Desktop Isolation"] --> S1["Fix: OpenInputDesktop +<br/>SetThreadDesktop"]
    F2["Off-Screen Window<br/>Coordinate Drift"] --> D2["Cause: 125% DPI<br/>Virtualization Scaling"] --> S2["Fix: Per-Monitor DPI v2<br/>Awareness Context"]
    F3["Keystrokes Captured<br/>by Host IDE Chat"] --> D3["Cause: Electron Host<br/>Focus Hijacking"] --> S3["Fix: Focus Guard<br/>AttachThreadInput + Z-Order"]
    F4["Click Missed Close<br/>Button ('X')"] --> D4["Cause: Window Spawned<br/>Past Viewport Edge"] --> S4["Fix: Programmatic Centering +<br/>WM_NCHITTEST Verification"]
```

### RCA 1: `0x80070006 (ERROR_INVALID_HANDLE)` on Screen Capture
- **Symptom:** `BitBlt` and `xcap::Monitor::capture_image()` failed with `RuntimeError: Invalid handle`.
- **Root Cause:** Subprocess shells launched inside agent sandboxes can inherit a non-interactive desktop (`ThreadDesktop`), disconnected from the interactive user window station (`WinSta0\default`).
- **Resolution:** Executed Win32 `OpenInputDesktop(0, 0, GENERIC_ALL)` + `SetThreadDesktop(hdesk)` inside `ensure_input_desktop` before capture and actuation routines.

### RCA 2: Coordinate Drift Under 125% Display Scaling
- **Symptom:** OS reported `1536x864` logical coordinates on a `1920x1080` physical monitor (`125%` scale), shifting mouse clicks off target.
- **Root Cause:** Without explicit DPI awareness on the native process, Windows DWM applied DPI virtualization scaling to Win32 metrics and mouse positioning.
- **Resolution:** Enabled `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)` on module initialization and desktop attachment, locking logical coordinates to $1:1$ physical pixels.

### RCA 3: Focus Hijacking by the Host Electron IDE
- **Symptom:** `execute_type` keystrokes landed in the host IDE prompt box instead of the target desktop window.
- **Root Cause:** Asynchronous command turnaround allowed the Electron host to reclaim foreground keyboard focus, while Windows Start Menu search inputs required extra initialization settle time.
- **Resolution:** Added adaptive `delay_ms` settling windows, Win32 Z-Order elevation, and explicit `AttachThreadInput` + `SetForegroundWindow` coupling (`focus_guard`).

### RCA 4: Window Controls Projected Outside Physical Viewport
- **Symptom:** Clicking the top-right close button (`X`) hit the background window instead of closing Notepad.
- **Root Cause:** Windows spawned Notepad with its right edge extending past `x = 1920` (`right = 1950`), clipping the close button out of the screen frame.
- **Resolution:** Repositioned/maximized target windows programmatically via Win32 `manage_window` and verified hit-test alignment (`WM_NCHITTEST` returning `HTCLOSE (20)`).
