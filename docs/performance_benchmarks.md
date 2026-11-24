# Performance & LLM Token Optimization Benchmarks

This report summarizes the measured before-and-after benchmarks across the native **Rust (`actuator_core`)** extension ([`actuator_core/src/lib.rs`](../actuator_core/src/lib.rs)) and **Python (`mcp_daemon`)** server ([`mcp_daemon/server.py`](../mcp_daemon/server.py)).

---

## 1. Benchmark Comparison (`1920x1080` Physical Display)

All measurements were executed under Per-Monitor DPI-Aware v2 (`1:1` physical pixel mapping) on a `1920x1080` display:

| Evaluated Metric | Baseline (`dev` RGB) | Optimized (`--release` + Pipeline) | Real Gain / Reduction |
| :--- | :---: | :---: | :---: |
| **Native Capture + Encode Latency (Rust)** | `940.73 ms` | **`140.36 ms`** | **$-85.1\%$ ($6.7\times$ faster)** |
| **Downscaling + Grayscale Time (Python)** | N/A | **`113.10 ms`** | In-memory `LANCZOS` resampling |
| **Total End-to-End Capture Latency** | `940.73 ms` | **`253.46 ms`** | **$-73.1\%$ total latency reduction** |
| **Average Base64 Visual Payload Size** | `197.88 KB` | **`49.93 KB`** | **$-74.8\%$ context/token reduction** |
| **Image Resolution Sent to Vision Model** | `1920x1080` (24-bit RGB) | **`1024x576`** (8-bit Grayscale `L`) | Preserved $16:9$ aspect ratio |
| **Serialized MCP Tools JSON Schema** | `5,419 bytes` | **`3,400 bytes`** | **$-37.3\%$ per-turn schema overhead** |

> [!TIP]
> The **74.8%** Base64 payload reduction (`197.88 KB` $\to$ `49.93 KB`) surpassed the target threshold while preserving UI button boundaries and small text legibility via `Image.Resampling.LANCZOS`.

---

## 2. Kernel Scheduling, GIL Release & Native Optimization (`actuator_core`)

1. **OS Scheduler Priority Elevation (`HIGH_PRIORITY_CLASS`):**
   - During `#[pymodule] fn actuator_core` initialization, the process elevates scheduling priority via `SetPriorityClass(GetCurrentProcess(), HIGH_PRIORITY_CLASS)`, preventing frame-capture starvation under concurrent browser/IDE CPU load.
2. **GIL-Free Execution (`py.allow_threads`):**
   - Both `get_screenshot` and `get_screenshot_raw` release Python's Global Interpreter Lock before running Win32 GDI capture (`BitBlt` + `GetDIBits`), `BGRA -> RGBA` conversion, and image encoding—keeping the Python `asyncio` MCP event loop responsive.
3. **LLVM Release Compilation (`--release`):**
   - Building with `maturin develop --release` reduced native capture + encoding latency from `940.73 ms` down to `140.36 ms`.

---

## 3. Token & Coordinate Pipeline Optimization (`mcp_daemon`)

1. **Visual Compression Pipeline (`process_screenshot_for_llm`):**
   - **Proportional Downscaling:** Caps the longest axis at `1024px` (`1920x1080` $\to$ `1024x576`), preserving exact $16:9$ aspect ratio. Because the MCP API enforces normalized coordinates $(x_{\text{rel}}, y_{\text{rel}}) \in [0.0, 1.0]$, coordinates inferred by the vision model on `1024x576` map algebraically without distortion onto `1920x1080` physical pixels via NumPy vectorized rounding.
   - **8-Bit Luminance Conversion (`mode="L"`):** Reduces channel depth from 24-bit RGB to 8-bit grayscale.
   - **Entropy-Optimized JPEG:** Compresses at `quality=60, optimize=True`, yielding **`~50 KB`** Base64 payloads.
2. **Schema & Metadata Minification:**
   - Compacted tool docstrings and Pydantic field descriptions (reducing schema serialization from `5,419 bytes` to `3,400 bytes`).
   - Configured compact JSON metadata serialization (`separators=(",", ":")`) to strip redundant whitespace.

---

## 4. Automated Test Verification

Validated by running [`test_actuator.py`](../test_actuator.py):
- Physical DPI-aware screen resolution detection (`1920x1080`).
- Automatic `LANCZOS` downscaling to `(1024, 576)` in 8-bit grayscale (`mode="L"`).
- Vectorized NumPy relative-to-pixel mapping: `(0.5, 0.5) -> (960, 540)` and upper boundary clamp `(1.0, 1.0) -> (1919, 1079)`.
- Immediate rejection of out-of-bounds normalized coordinates (`< 0.0` or `> 1.0`).
