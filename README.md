# Hybrid Rust + Python MCP Computer Use Orchestrator

> **Personal R&D & Continuous Learning Project — High-performance desktop GUI automation & AI infrastructure daemon** uniting a low-level **Rust native actuator (`actuator_core`)** with an asynchronous **Python Model Context Protocol server (`mcp_daemon`)** for deterministic, low-latency LLM computer-use agents on Windows.

[![Rust](https://img.shields.io/badge/Rust-2021%20%7C%20PyO3%20abi3-orange?logo=rust&logoColor=white)](./actuator_core/Cargo.toml)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20%7C%20Asyncio-blue?logo=python&logoColor=white)](./mcp_daemon/server.py)
[![MCP](https://img.shields.io/badge/Protocol-MCP%202.x%20(stdio)-purple)](./mcp_daemon/server.py)
[![Win32](https://img.shields.io/badge/Win32%20GDI-Per--Monitor%20DPI%20v2-0078D6)](./docs/dpi_resilience_and_z_order.md)
[![Performance](https://img.shields.io/badge/E2E%20Latency--73.1%25%20%7C%20Tokens--74.8%25-brightgreen)](./docs/performance_benchmarks.md)

---

## Executive Summary & Engineering Impact

Connecting multimodal Large Language Models (LLMs) directly to native operating system interfaces presents severe bottlenecks in pure-Python automation stacks: Global Interpreter Lock (GIL) contention during screen capture, DPI coordinate drift under display scaling, silent background focus hijacking, and bloated RGB screenshot payloads that inflate token consumption. Built independently as a self-directed R&D project outside work to deepen my systems engineering skills in Rust and AI agent protocols, this repository implements a **production-hardened hybrid architecture (`v0.4.1`)**:
- **Native Rust Core (`actuator_core` via PyO3 + Maturin):** Executes Win32 GDI screen capture (`BitBlt` + `GetDIBits`) and JPEG compression outside Python's GIL (`py.allow_threads`), enforces `HIGH_PRIORITY_CLASS` OS scheduling, attaches non-interactive subprocess threads cleanly to the active input desktop (`WinSta0\default` via `OpenInputDesktop` + `SetThreadDesktop`), and guards input injection with RAII `BlockInput` locking.
- **LLM-Optimized MCP Daemon (`mcp_daemon`):** Exposes **8 stdio MCP tools** operating on resolution-invariant normalized coordinates `[0.0, 1.0]` mapped vectorially via NumPy, and applies a `1024px` 8-bit grayscale `LANCZOS` visual compression pipeline that cuts image token payloads by **74.8%**.

---

## System Architecture & Closed-Loop Visual Feedback

Every actuation tool executes a closed-loop **Perception $\to$ Action $\to$ Stabilization $\to$ Verification** cycle:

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

## Performance & Token Optimization Benchmarks (`1920x1080`)

Measured end-to-end on native `1920x1080` Per-Monitor DPI-Aware v2 display hardware:

| Metric | Baseline (`dev` RGB) | Optimized (`--release` + 1024px Grayscale) | Measured Gain |
| :--- | :---: | :---: | :---: |
| **Native Capture + Encode Latency (Rust)** | `940.73 ms` | **`140.36 ms`** | **-85.1% ($6.7\times$ faster)** |
| **End-to-End Capture Latency (Capture + LLM Pipeline)** | `940.73 ms` | **`253.46 ms`** | **-73.1% ($3.7\times$ faster)** |
| **Visual Payload Size (Base64 Image)** | `197.88 KB` | **`49.93 KB`** | **-74.8% token/context traffic** |
| **Serialized MCP Tools JSON Schema** | `5,419 bytes` | **`3,400 bytes`** | **-37.3% per-turn fixed overhead** |

---

## Systems Engineering & Architectural Trade-Offs

1. **Hybrid Rust (`PyO3` + `abi3`) + Python (`asyncio`) vs. Pure Python:**
   - Moving Win32 GDI frame capture, `BGRA -> RGBA` channel swizzling, and JPEG encoding into `--release` Rust inside `py.allow_threads` eliminates GIL blocking on the `asyncio` MCP event loop and cuts native capture latency by **85.1%**.
2. **Normalized `[0.0, 1.0]` Coordinates + `1024px` Grayscale `LANCZOS` Pipeline:**
   - Exposing resolution-independent `[0.0, 1.0]` coordinates mapped via vectorized NumPy (`np.clip(np.rint(dims * coords_rel), 0, dims - 1)`) decouples LLM spatial reasoning from physical monitor resolution. Downscaling to max `1024px` 8-bit grayscale (`mode="L"`, JPEG `quality=60, optimize=True`) shrinks payloads from `197.88 KB` to `49.93 KB` without degrading UI text/button legibility.
3. **Interactive Desktop Session Binding & Per-Monitor DPI Awareness v2:**
   - Agent subprocess shells can inherit non-interactive Windows desktops (`ERROR_INVALID_HANDLE / 0x80070006`). Calling `OpenInputDesktop` + `SetThreadDesktop` reconnects the actuator thread to `WinSta0\default`, while `DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2` enforces exact $1:1$ physical pixel coordinates even at 125%/150% OS scaling.
4. **Deterministic Z-Order, Focus Guard & Environmental Hardening:**
   - Combines `EnumWindows` + `ShowWindow(SW_RESTORE / SW_MAXIMIZE)` + `AttachThreadInput` (`focus_guard`) to eliminate Alt+Tab thumbnail collisions; protects physical input via RAII `InputBlockGuard` (`BlockInput`); prevents OS sleep via `SetThreadExecutionState`; suppresses Windows toast popups via `winreg` (`atexit`-restored); and enforces `MIN_TOOL_COOLDOWN = 1.2s`.

---

## Exposed MCP Tool Surface (8 Tools)

1. **`capture_screen`**: Captures an optimized `1024px` grayscale JPEG screenshot in Base64 alongside physical `(screen_width, screen_height)` metadata.
2. **`execute_click`**: Moves cursor and triggers `left` / `right` / `middle` click at normalized coordinates `(x_rel, y_rel)` $\in [0.0, 1.0]$, returning visual feedback.
3. **`execute_type`**: Injects text into the focused window (protected by `focus_guard`) with optional `press_enter` and adaptive stabilization delay.
4. **`execute_press_key`**: Dispatches single keystrokes (`enter`, `tab`, `esc`, `backspace`, `win`, arrows, `f1`–`f12`, `delete`).
5. **`execute_hotkey`**: Executes ordered key combinations (e.g., `["win", "r"]`, `["ctrl", "c"]`, `["alt", "f4"]`).
6. **`execute_scroll`**: Scrolls vertically or horizontally (`up`, `down`, `left`, `right`).
7. **`execute_move`**: Repositions the cursor cleanly to `(x_rel, y_rel)` $\in [0.0, 1.0]$ without clicking.
8. **`manage_window`**: Uses Win32 `EnumWindows` + `focus_guard` to restore, foreground, and maximize a specific window matching an exact active tab or document title substring.

---

## Engineering Deep-Dive Documentation
- **[Architecture & Root Cause Analysis (RCA)](./docs/architecture_and_rca.md)** — Initial 4-phase design, End-to-End validation, and Win32 RCA resolutions (`0x80070006`, DPI scaling, Electron focus hijacking, off-viewport `WM_NCHITTEST`).
- **[Performance & Token Optimization Benchmarks](./docs/performance_benchmarks.md)** — Before/After measurements, GIL release details, `LANCZOS` grayscale compression, and MCP schema minification.
- **[Per-Monitor DPI v2, Resilience & Z-Order Management (`v0.4.1`)](./docs/dpi_resilience_and_z_order.md)** — Multi-monitor `VirtualScreen`, RAII `InputBlockGuard`, `manage_window` design, and OS edge-case roadmap.

### Related Portfolio Showcase
- **[`enterprise-dataops-automation-suite`](https://github.com/kakaroto59/enterprise-dataops-automation-suite)** *(Central Engineering Portfolio Hub)* — 6-chapter Telecom DataOps automation belt in Python, Pandas & NumPy (NumPy KML sector polygons, spectrum consolidation, $O(N)$ hash-join sync, vectorized validator, atomic compliance auditor, and SLA ETL) plus upcoming workplace & R&D tracks.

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

## Build, Test & Execution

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
