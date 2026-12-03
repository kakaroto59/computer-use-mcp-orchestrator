# Hybrid Rust + Python MCP Computer Use Orchestrator

> Hybrid Rust (`PyO3`/`abi3`) and Python (`asyncio`) MCP server for deterministic Windows desktop automation and visual feedback.

[![Rust](https://img.shields.io/badge/Rust-2021%20%7C%20PyO3%20abi3-orange?logo=rust&logoColor=white)](./actuator_core/Cargo.toml)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20%7C%20Asyncio-blue?logo=python&logoColor=white)](./mcp_daemon/server.py)
[![MCP](https://img.shields.io/badge/Protocol-MCP%202.x%20(stdio)-purple)](./mcp_daemon/server.py)
[![Win32](https://img.shields.io/badge/Win32%20GDI-Per--Monitor%20DPI%20v2-0078D6)](./docs/dpi_resilience_and_z_order.md)
[![Performance](https://img.shields.io/badge/E2E%20Latency-253ms%20%7C%20Payload%20~50KB-brightgreen)](./docs/performance_benchmarks.md)

---

## Overview

Pure-Python desktop automation hits four practical bottlenecks on Windows: GIL contention during screen capture, DPI coordinate drift under display scaling, background focus loss, and heavy RGB screenshot payloads. I built this project outside work (`v0.4.1`) to learn Rust/Win32 systems programming and split those layers cleanly:

- **Rust Native Core (`actuator_core`, PyO3 + Maturin):** Runs Win32 GDI capture (`BitBlt` + `GetDIBits`) and JPEG compression inside `py.allow_threads` so Python never blocks. It sets `HIGH_PRIORITY_CLASS`, attaches subprocess threads to `WinSta0\default` via `OpenInputDesktop` + `SetThreadDesktop`, and locks physical mouse/keyboard input with RAII `BlockInput`.
- **Python MCP Daemon (`mcp_daemon`, `asyncio`):** Serves 8 stdio MCP tools operating on `[0.0, 1.0]` normalized coordinates mapped with NumPy. A `1024px` 8-bit grayscale `LANCZOS` pipeline compresses screenshots down to ~50 KB for model consumption.

---

## Closed-Loop Visual Execution

Every actuation tool runs through a four-step **Perception $\to$ Action $\to$ Stabilization $\to$ Verification** cycle:

```mermaid
flowchart LR
    LLM["LLM Agent / MCP Host"] -->|"JSON-RPC stdio<br/>(x_rel, y_rel in [0.0, 1.0])"| MCP["Python MCP Daemon<br/>(mcp_daemon/server.py)"]
    MCP -->|"apply_cpu_cooldown (1.2s)<br/>NumPy Vectorized Coord Map"| CORE["Rust Native Module (PyO3)<br/>(actuator_core/src/lib.rs)"]

    subgraph Win32["Windows Kernel & GDI Layer"]
        CORE -->|"ensure_input_desktop +<br/>DPI Per-Monitor v2"| GDI["Win32 GDI Capture<br/>BitBlt + GetDIBits (GIL-Free)"]
        CORE -->|"InputBlockGuard (RAII) +<br/>AttachThreadInput Focus Guard"| INPUT["Enigo OS Input +<br/>Z-Order HWND Management"]
    end

    GDI -->|"Raw Buffer (140.36 ms)"| PIPE["LANCZOS 1024px Grayscale<br/>JPEG q=60 Pipeline"]
    PIPE -->|"Base64 ImageContent (~50 KB)<br/>+ Compact JSON Metadata"| LLM
```

---

## Benchmarks (`1920x1080`)

Measured end-to-end on native `1920x1080` Per-Monitor DPI v2 hardware:

| Metric | Baseline (`dev` RGB) | Optimized (`--release` + 1024px Grayscale) | Gain |
| :--- | :---: | :---: | :---: |
| **Native Capture + Encode Latency (Rust)** | `940.73 ms` | **`140.36 ms`** | **-85.1% ($6.7\times$ faster)** |
| **End-to-End Capture Latency (Capture + LLM Pipeline)** | `940.73 ms` | **`253.46 ms`** | **-73.1% ($3.7\times$ faster)** |
| **Visual Payload Size (Base64 Image)** | `197.88 KB` | **`49.93 KB`** | **-74.8% traffic/tokens** |
| **Serialized MCP Tools JSON Schema** | `5,419 bytes` | **`3,400 bytes`** | **-37.3% fixed schema size** |

---

## Architectural Notes

1. **Hybrid Rust + Python vs. Pure Python:** Running Win32 GDI capture, `BGRA -> RGBA` swizzling, and JPEG encoding in `--release` Rust inside `py.allow_threads` avoids blocking Python's `asyncio` loop and drops native capture time from `940.73 ms` to `140.36 ms`.
2. **Normalized `[0.0, 1.0]` Coordinates + `1024px` Grayscale:** Mapping relative coordinates via NumPy (`np.clip(np.rint(dims * coords_rel), 0, dims - 1)`) keeps agent coordinates independent of physical screen resolution. Grayscale `LANCZOS` resize (`mode="L"`, JPEG `quality=60, optimize=True`) shrinks payloads from `197.88 KB` to `49.93 KB` while keeping UI labels readable.
3. **Interactive Desktop Binding & Per-Monitor DPI v2:** Background agent shells often inherit non-interactive desktops (`ERROR_INVALID_HANDLE / 0x80070006`). Calling `OpenInputDesktop` + `SetThreadDesktop` rebinds execution to `WinSta0\default`, and `DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2` keeps pixel clicks 1:1 even under 125% or 150% OS scaling.
4. **Window Z-Order, Focus Lock & OS Hardening:** Window targeting uses `EnumWindows`, `ShowWindow`, and `AttachThreadInput` (`focus_guard`) to avoid Alt+Tab focus stealing. Physical input stays locked behind RAII `InputBlockGuard` during actuation. On the environment side, `SetThreadExecutionState` blocks idle sleep, `winreg` suppresses Windows toasts (`atexit`-restored), and `MIN_TOOL_COOLDOWN` enforces a `1.2s` pause between actions.

---

## MCP Tool Surface (8 Tools)

1. **`capture_screen`**: Returns a `1024px` grayscale Base64 JPEG screenshot alongside physical `(screen_width, screen_height)` dimensions.
2. **`execute_click`**: Moves the cursor and fires `left` / `right` / `middle` clicks at `(x_rel, y_rel)` $\in [0.0, 1.0]$.
3. **`execute_type`**: Types text into the active window (guarded by `focus_guard`) with optional `press_enter` and stabilization delay.
4. **`execute_press_key`**: Dispatches single keys (`enter`, `tab`, `esc`, `backspace`, `win`, arrows, `f1`–`f12`, `delete`).
5. **`execute_hotkey`**: Runs key combinations (e.g., `["win", "r"]`, `["ctrl", "c"]`, `["alt", "f4"]`).
6. **`execute_scroll`**: Scrolls vertically or horizontally (`up`, `down`, `left`, `right`).
7. **`execute_move`**: Moves the cursor to `(x_rel, y_rel)` $\in [0.0, 1.0]$ without clicking.
8. **`manage_window`**: Finds a window by exact tab or document title substring via `EnumWindows`, restores it, focuses it, and maximizes it.

---

## Docs & Related Work

- [Architecture & Root Cause Analysis (RCA)](./docs/architecture_and_rca.md) — 4-phase loop, E2E test runs, and Win32 RCA fixes (`0x80070006`, DPI drift, Electron focus stealing, `WM_NCHITTEST`).
- [Performance & Token Benchmarks](./docs/performance_benchmarks.md) — Before/after timing, GIL release, grayscale pipeline, and JSON schema shrinking.
- [DPI Resilience & Z-Order (`v0.4.1`)](./docs/dpi_resilience_and_z_order.md) — Multi-monitor `VirtualScreen`, `InputBlockGuard`, `manage_window`, and known OS limits.
- **[`enterprise-dataops-automation-suite`](https://github.com/kakaroto59/enterprise-dataops-automation-suite)** — Companion repository with 6 vectorized Telecom DataOps pipelines in Python, Pandas, and NumPy.

---

## Repository Structure

```text
computer-use-mcp-orchestrator/
├── actuator_core/                         # Native Rust PyO3 extension (Win32 GDI + Enigo)
│   ├── Cargo.toml                         # Dependencies: pyo3 (abi3-py310), enigo, xcap, image, windows
│   └── src/
│       └── lib.rs                         # GIL-free GDI capture, Focus Guard, InputBlockGuard, DPI v2
├── mcp_daemon/                            # Python asyncio Model Context Protocol (MCP) server
│   ├── __init__.py
│   ├── requirements.txt                   # mcp, maturin, pydantic, Pillow, numpy
│   └── server.py                          # stdio MCP server, [0.0, 1.0] NumPy mapping, 1024px pipeline
├── docs/
│   ├── architecture_and_rca.md            # System architecture & Win32 RCA documentation
│   ├── performance_benchmarks.md          # Latency & LLM token optimization benchmarks
│   └── dpi_resilience_and_z_order.md      # Resilience v0.4.1, Z-Order & DPI Per-Monitor v2
├── antigravity_mcp_config.json            # Portable MCP host configuration template
├── test_actuator.py                       # Integration test & latency benchmark suite
└── README.md
```

---

## Build, Test & Run

### 1. Build Native Rust Extension (Release Mode)
```powershell
.\mcp_daemon\venv\Scripts\maturin.exe develop --release --manifest-path .\actuator_core\Cargo.toml
```

### 2. Run Integration Tests & Benchmarks
```powershell
$env:PYTHONPATH = (Get-Location).Path
.\mcp_daemon\venv\Scripts\python.exe test_actuator.py
```

### 3. Start the MCP Server (`stdio`)
```powershell
$env:PYTHONPATH = (Get-Location).Path
.\mcp_daemon\venv\Scripts\python.exe -m mcp_daemon.server
```
