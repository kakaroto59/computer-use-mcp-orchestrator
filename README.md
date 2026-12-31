# Hybrid Rust + Python MCP Computer Use Orchestrator

> Hybrid Rust (`PyO3`/`abi3`) and Python (`asyncio`) MCP server for deterministic Windows desktop automation and visual feedback.

[![Rust](https://img.shields.io/badge/Rust-2021%20%7C%20PyO3%20abi3-orange?logo=rust&logoColor=white)](./actuator_core/Cargo.toml)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20%7C%20Asyncio-blue?logo=python&logoColor=white)](./mcp_daemon/server.py)
[![MCP](https://img.shields.io/badge/Protocol-MCP%202.x%20(stdio)-purple)](./mcp_daemon/server.py)
[![Win32](https://img.shields.io/badge/Win32%20GDI-Per--Monitor%20DPI%20v2-0078D6)](./docs/dpi_resilience_and_z_order.md)
[![Performance](https://img.shields.io/badge/E2E%20Latency-253ms%20%7C%20Payload%20~50KB-brightgreen)](./docs/performance_benchmarks.md)
[![License](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-red)](./LICENSE)

---

## Overview

On Windows, pure-Python desktop automation runs into GIL stalls during screen capture, DPI coordinate drift under display scaling, background focus loss, and bloated RGB payloads. I built this project outside work (`v0.5.0`) to learn Rust/Win32 systems programming and keep those layers separate.

- **Rust Native Core (`actuator_core`, PyO3 + Maturin):** Handles Win32 GDI capture (`BitBlt` + `GetDIBits`), JPEG compression, and smoothed `drag_drop` interpolation inside `py.allow_threads` so Python stays responsive. It also sets `HIGH_PRIORITY_CLASS`, rebinds subprocess threads to `WinSta0\default`, enumerates Z-order windows via `EnumWindows`, and blocks physical input during clicks/drags with RAII `BlockInput`.
- **Python MCP Daemon (`mcp_daemon`, `asyncio`):** Exposes 11 stdio JSON-RPC tools operating on `[0.0, 1.0]` normalized coordinates mapped with NumPy. Each actuation tool returns its post-action screenshot inline inside an Observe–Act–Verify (OAV) cycle.

```mermaid
flowchart LR
    LLM["GUI Agent / CUA<br/>(desktop-operator)"] -->|"JSON-RPC stdio<br/>(x_rel, y_rel in [0.0, 1.0])"| MCP["Python MCP Daemon<br/>(mcp_daemon/server.py)"]
    MCP -->|"apply_cpu_cooldown (0.35s)<br/>NumPy Vectorized Coord Map"| CORE["Rust Native Module (PyO3)<br/>(actuator_core/src/lib.rs)"]

    subgraph Win32["Windows Kernel & GDI Layer"]
        CORE -->|"ensure_input_desktop +<br/>DPI Per-Monitor v2"| GDI["Win32 GDI Capture<br/>BitBlt + GetDIBits (GIL-Free)"]
        CORE -->|"InputBlockGuard (RAII) +<br/>AttachThreadInput Focus Guard"| INPUT["Enigo OS Input + Drag +<br/>Z-Order HWND Enumeration"]
    end

    GDI -->|"Raw Buffer (140.36 ms)"| PIPE["LANCZOS 1024px Grayscale<br/>or On-Demand RGB Crop"]
    PIPE -->|"Base64 ImageContent<br/>+ Compact JSON Metadata"| LLM
```

---

## Why `v0.5.0` Switched to a Hybrid CUA Loop

After `v0.4.1`, I had to pick between driving the server with a simple skill (`SKILL.md`) or a standalone GUI agent (CUA, Computer Use Agent). A skill alone works for two or three clicks, then collapses once 20–30 screenshots pile up in the main chat context. A standalone CUA isolates those screenshots by treating the desktop like an API, though it has no built-in playbooks for specific apps.

In `v0.4.1`, a few rough edges stood out too: redundant post-action `capture_screen` calls (actions already return a screenshot), grayscale-only output hiding colors and tiny fonts, a stacked `1.2s` pre-call cooldown on top of `delay_ms`, and missing primitives (`list_windows`, double-click, and `drag_drop`).

I went with a hybrid setup: an API/CLI/MCP-first router skill (`desktop-automation`) delegates multi-step visual work to an isolated `desktop-operator` subagent running the trimmed OAV loop with a 3-attempt circuit breaker and a HITL (Human-in-the-Loop) pause gate. Changes were grouped into three tiers:

- **Tier 1 (shipped):** `list_windows`, on-demand RGB `capture_region`, `color` flag on `capture_screen`, `clicks=1|2` on `execute_click`, and `MIN_TOOL_COOLDOWN` cut from `1.2s` to `0.35s`.
- **Tier 2 (shipped):** Rust `drag_drop` (GIL-free linear interpolation under `InputBlockGuard` and `focus_guard`, guaranteed button release on error) exposed as `execute_drag`.
- **Tier 3 (rejected):** Windows UIA (Accessibility Tree) was cut because deep Electron/Chrome trees stall 2–5s and custom GPU/Canvas UIs expose empty trees; global high-res RGB capture on every turn was cut to avoid 3–4× token inflation on routine clicks.

All 11 checks (5 core + E1–E6) passed in `test_harness_window.py` on `1920x1080` Per-Monitor DPI v2 — 0 px drift across 5 DPI anchors, zero GDI handle leak after 50 captures, exact ABNT2 typing, Focus Assist restored to `0`, full `1032 px` drag with `released=True`, plus HITL confirmation and a 3-attempt circuit-breaker stop.

Full sequential write-up, tradeoff table, and measured logs: [docs/v0_5_0_cua_architecture_and_validation.md](./docs/v0_5_0_cua_architecture_and_validation.md).

---

## Benchmarks (`1920x1080`)

Measured end-to-end on native `1920x1080` Per-Monitor DPI v2 hardware:

| Metric | Baseline (`dev` RGB) | Optimized (`--release` + 1024px Grayscale) | Gain |
| :--- | :---: | :---: | :---: |
| **Native Capture + Encode Latency (Rust)** | `940.73 ms` | **`140.36 ms`** | **-85.1% ($6.7\times$ faster)** |
| **End-to-End Capture Latency (Capture + LLM Pipeline)** | `940.73 ms` | **`253.46 ms`** | **-73.1% ($3.7\times$ faster)** |
| **Visual Payload Size (Base64 Image)** | `197.88 KB` | **`49.93 KB`** | **-74.8% traffic/tokens** |
| **Serialized Schema (`v0.4.1`, 8 tools → `v0.5.0`, 11 tools)** | `5,419 B` | **`3,400 B` → `6,862 B`** | Compact schema with 3 new tools |

---

## Architectural Notes

1. **Hybrid Rust + Python vs. Pure Python:** Win32 GDI capture, `BGRA -> RGBA` swizzling, JPEG encoding, and `drag_drop` interpolation all run in `--release` Rust inside `py.allow_threads`. On `1920x1080`, native capture time dropped from ~940 ms (`dev`) to ~140 ms (`--release`).
2. **Normalized `[0.0, 1.0]` Coordinates + Selective Color:** NumPy maps relative coordinates (`np.clip(np.rint(dims * coords_rel), 0, dims - 1)`) independently of screen resolution. Routine captures stay `mode="L"` at `1024px` (`quality=60`, ~50–65 KB); `capture_region` crops at native resolution first and switches to `mode="RGB"` only when requested.
3. **Interactive Desktop Binding & Per-Monitor DPI v2:** Background agent shells often inherit non-interactive desktops (`ERROR_INVALID_HANDLE / 0x80070006`). Calling `OpenInputDesktop` + `SetThreadDesktop` rebinds execution to `WinSta0\default`, and `DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2` keeps pixel clicks exact across scaling factors.
4. **Window Z-Order, Focus Lock & OS Hardening:** Window targeting uses `EnumWindows`, `ShowWindow`, and `AttachThreadInput` (`focus_guard`) to avoid Alt+Tab focus stealing. `SetThreadExecutionState` blocks idle sleep, `winreg` suppresses Windows toasts (restored in `atexit` and `finally`), and `MIN_TOOL_COOLDOWN` is set to `0.35s`.

---

## MCP Tool Surface (11 Tools)

1. **`list_windows`**: Returns visible desktop window titles in Z-order (filters blank and shell noise titles, zero image tokens).
2. **`manage_window`**: Finds a window by exact tab or document title substring via `EnumWindows`, restores it, focuses it, and maximizes it.
3. **`capture_screen`**: Returns a `1024px` grayscale Base64 JPEG (or RGB with `color=True`) alongside physical `(screen_width, screen_height)`.
4. **`capture_region`**: Crops a normalized box `(x1_rel, y1_rel, x2_rel, y2_rel)` from native resolution before resizing (`color=True` by default) for small text and color checks.
5. **`execute_click`**: Moves the cursor and fires `left` / `right` / `middle` single or double clicks (`clicks=1|2`) at `(x_rel, y_rel)` $\in [0.0, 1.0]$, returning a post-action screenshot.
6. **`execute_drag`**: Smoothly drags between two normalized points with GIL-free linear interpolation, `duration_ms`, and guaranteed button release on error, returning a post-action screenshot.
7. **`execute_type`**: Types text into the active window (guarded by `focus_guard`) with optional `press_enter` and stabilization delay.
8. **`execute_press_key`**: Dispatches single keys (`enter`, `tab`, `esc`, `backspace`, `win`, arrows, `f1`–`f12`, `delete`).
9. **`execute_hotkey`**: Runs key combinations (e.g., `["win", "r"]`, `["ctrl", "c"]`, `["alt", "f4"]`).
10. **`execute_scroll`**: Scrolls vertically or horizontally (`up`, `down`, `left`, `right`).
11. **`execute_move`**: Moves the cursor to `(x_rel, y_rel)` $\in [0.0, 1.0]$ without clicking.

---

## Docs & Related Work

- [`v0.5.0` Hybrid CUA Architecture, Tradeoffs & Validation](./docs/v0_5_0_cua_architecture_and_validation.md) — Skill vs. GUI Agent, bottlenecks, Tier 1/2/3 tradeoff matrix, 11-test plan, and measured evidence.
- [Architecture & Root Cause Analysis (RCA)](./docs/architecture_and_rca.md) — 4-phase loop, E2E test runs, and Win32 RCA fixes (`0x80070006`, DPI drift, Electron focus stealing, `WM_NCHITTEST`).
- [Performance & Token Benchmarks](./docs/performance_benchmarks.md) — Before/after timing, GIL release, grayscale pipeline, and JSON schema shrinking.
- [DPI Resilience & Z-Order (`v0.4.1`)](./docs/dpi_resilience_and_z_order.md) — Multi-monitor `VirtualScreen`, `InputBlockGuard`, `manage_window`, and known OS limits.
- [Interactive Architecture Flowchart](./fluxograma_arquitetura.html) — Visual architecture diagram (HTML).
- [Reusable Antigravity Templates](./examples/antigravity/README.md) — Portable `desktop-operator` subagent and `desktop-automation` router skill.
- **[`enterprise-dataops-automation-suite`](https://github.com/kakaroto59/enterprise-dataops-automation-suite)** — Companion repository with 6 vectorized Telecom DataOps pipelines in Python, Pandas, and NumPy.

---

## Repository Structure

```text
computer-use-mcp-orchestrator/
├── actuator_core/                         # Native Rust PyO3 extension (Win32 GDI + Enigo)
│   ├── Cargo.toml                         # v0.5.0: pyo3 (abi3-py310), enigo, xcap, image, windows
│   └── src/
│       └── lib.rs                         # GIL-free GDI capture, drag_drop, list_windows, Focus Guard, DPI v2
├── mcp_daemon/                            # Python asyncio Model Context Protocol (MCP) server
│   ├── __init__.py
│   ├── requirements.txt                   # mcp, maturin, pydantic, Pillow, numpy
│   └── server.py                          # stdio MCP server (11 tools), 0.35s cooldown, RGB crop pipeline
├── docs/
│   ├── v0_5_0_cua_architecture_and_validation.md  # Hybrid CUA decision, Tier 1-3 tradeoffs & test evidence
│   ├── architecture_and_rca.md            # System architecture & Win32 RCA documentation
│   ├── performance_benchmarks.md          # Latency & LLM token optimization benchmarks
│   └── dpi_resilience_and_z_order.md      # Resilience, Z-Order & DPI Per-Monitor v2
├── examples/
│   └── antigravity/                       # Portable subagent & router skill templates
│       ├── README.md
│       ├── agents/desktop-operator.md
│       └── skills/desktop-automation/SKILL.md
├── antigravity_mcp_config.json            # Portable MCP host configuration template
├── fluxograma_arquitetura.html            # Interactive HTML architecture flowchart
├── test_harness_window.py                 # Cross-process DPI-aware Tkinter test sandbox
├── test_actuator.py                       # v0.5.0 validation suite (Core 1-4 + Extras E1-E5)
├── LICENSE                                # PolyForm Noncommercial License 1.0.0
└── README.md
```

---

## Build, Test & Run

### 1. Build Native Rust Extension (Release Mode)
```powershell
# Required when building PyO3 0.23 abi3 wheels against Python 3.14
$env:PYO3_USE_ABI3_FORWARD_COMPATIBILITY = "1"
.\mcp_daemon\venv\Scripts\maturin.exe develop --release --manifest-path .\actuator_core\Cargo.toml
```

### 2. Run Validation Suite (Harness + Core 1–4 + Extras E1–E5)
```powershell
$env:PYTHONPATH = (Get-Location).Path
.\mcp_daemon\venv\Scripts\python.exe test_actuator.py
```

### 3. Start the MCP Server (`stdio`)
```powershell
$env:PYTHONPATH = (Get-Location).Path
.\mcp_daemon\venv\Scripts\python.exe -m mcp_daemon.server
```

---

## License

Licensed under the [PolyForm Noncommercial License 1.0.0](./LICENSE) (`PolyForm-Noncommercial-1.0.0`). Personal, educational, research, and noncommercial use is permitted; commercial use requires separate written permission from the author.

`Required Notice: Copyright 2026 João Vitor Ferreira Oliveira (https://github.com/kakaroto59/computer-use-mcp-orchestrator)`
