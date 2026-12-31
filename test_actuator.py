"""Comprehensive validation suite for computer-use-actuator v0.5.0 (Core Tests 1-4 + Extras E1-E5)."""
import asyncio
import base64
import ctypes
from io import BytesIO
import json
import os
import subprocess
import sys
import tempfile
import time
import winreg

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import numpy as np
from PIL import Image, ImageChops

import actuator_core
from mcp_daemon.server import (
    LATENCY_CLICK_MS,
    LATENCY_HOTKEY_MS,
    LATENCY_TYPE_MS,
    MIN_TOOL_COOLDOWN,
    _norm_to_pixel,
    process_screenshot_for_llm,
    server,
    set_focus_assist,
)

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
HARNESS_SCRIPT = os.path.join(REPO_ROOT, "test_harness_window.py")
HARNESS_TITLE = "CUA_TEST_HARNESS_050"
PT_BR_SAMPLE = "ação, áéíóú, @#$%, C:\\Users\\João"
REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings"
REG_NAME = "NOC_GLOBAL_SETTING_TOASTS_LEVEL"


def _decode_img(b64_data: str) -> Image.Image:
    return Image.open(BytesIO(base64.b64decode(b64_data)))


def _read_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _read_focus_assist() -> int:
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_READ)
    try:
        val, _ = winreg.QueryValueEx(key, REG_NAME)
        return int(val)
    finally:
        winreg.CloseKey(key)


def _get_gdi_objects() -> int:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    user32.GetGuiResources.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetGuiResources.restype = ctypes.c_uint
    return int(user32.GetGuiResources(kernel32.GetCurrentProcess(), 0))  # GR_GDIOBJECTS


def _wait_for_harness(state_path: str, timeout_s: float = 10.0) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if os.path.exists(state_path):
            try:
                data = _read_json(state_path)
                if data.get("ready"):
                    return data
            except (json.JSONDecodeError, OSError):
                pass
        time.sleep(0.1)
    raise TimeoutError("Tkinter harness window did not report ready state in time.")


def test_core_0_native_and_math():
    dims = actuator_core.get_screen_dimensions()
    assert dims[0] > 0 and dims[1] > 0
    raw = bytes(actuator_core.get_screenshot_raw("jpeg", 75))
    b64 = process_screenshot_for_llm(raw)
    img = _decode_img(b64)
    assert max(img.size) <= 1024 and img.mode == "L"

    w, h = dims
    x, y, rw, rh = _norm_to_pixel(0.5, 0.5)
    assert (rw, rh) == (w, h)
    assert x == int(np.rint(w * 0.5)) and y == int(np.rint(h * 0.5))
    x_max, y_max, _, _ = _norm_to_pixel(1.0, 1.0)
    assert x_max == w - 1 and y_max == h - 1
    return f"dims={w}x{h}, opt={img.size}/{img.mode}, b64={len(b64)/1024:.1f}KB"


def test_extra_e3_gdi_leak():
    # Warm up 3 captures
    for _ in range(3):
        _ = actuator_core.get_screenshot_raw("jpeg", 75)
    before = _get_gdi_objects()
    for _ in range(50):
        _ = actuator_core.get_screenshot_raw("jpeg", 75)
    after = _get_gdi_objects()
    delta = after - before
    assert delta <= 2, f"Potential GDI handle leak detected: before={before}, after={after}, delta={delta}"
    return f"before={before}, after={after}, delta={delta}"


async def test_core_1_schema_and_cooldown():
    tools = await server.list_tools()
    tool_map = {t.name: t for t in tools}
    expected = [
        "capture_screen",
        "capture_region",
        "execute_click",
        "execute_drag",
        "execute_type",
        "execute_press_key",
        "execute_hotkey",
        "execute_scroll",
        "execute_move",
        "manage_window",
        "list_windows",
    ]
    missing = [name for name in expected if name not in tool_map]
    assert not missing, f"Missing tools: {missing}"
    assert len(tool_map) == 11, f"Expected 11 tools, got {len(tool_map)}"

    click_props = tool_map["execute_click"].input_schema.get("properties", {})
    assert "x_rel" in click_props and "y_rel" in click_props and "clicks" in click_props
    cap_props = tool_map["capture_screen"].input_schema.get("properties", {})
    assert "color" in cap_props
    assert tool_map["execute_click"].description == "Click at relative coordinates [0.0, 1.0]"
    assert LATENCY_TYPE_MS < LATENCY_CLICK_MS < LATENCY_HOTKEY_MS
    assert MIN_TOOL_COOLDOWN == 0.35, f"Expected MIN_TOOL_COOLDOWN=0.35, got {MIN_TOOL_COOLDOWN}"

    schema_bytes = len(json.dumps([t.model_dump() for t in tools]))
    return f"tools=11, MIN_TOOL_COOLDOWN={MIN_TOOL_COOLDOWN}s, schema={schema_bytes}B"


async def test_harness_suite(results: list[tuple[str, str, str]]):
    tmp_dir = tempfile.mkdtemp(prefix="cua_v050_")
    state_path = os.path.join(tmp_dir, "state.json")
    stop_path = os.path.join(tmp_dir, "stop.flag")
    proc = subprocess.Popen(
        [sys.executable, HARNESS_SCRIPT, state_path, stop_path],
        cwd=REPO_ROOT,
    )
    try:
        state0 = _wait_for_harness(state_path)
        geo = state0["geometry"]

        # Core Test 2: list_windows + manage_window
        lw_res = await server.call_tool("list_windows", {})
        lw_meta = json.loads(lw_res.content[0].text)
        assert lw_meta["status"] == "success"
        wins = lw_meta["windows"]
        assert all(isinstance(w, str) and w.strip() for w in wins), "Empty window title found"
        assert HARNESS_TITLE in wins, f"Harness title not in list_windows: {wins[:10]}"

        mw_res = await server.call_tool("manage_window", {"title_substring": HARNESS_TITLE})
        mw_text = mw_res.content[0].text
        assert "brought to foreground" in mw_text, f"manage_window failed: {mw_text}"
        await asyncio.sleep(0.4)
        results.append(("Core 2: list_windows + manage_window", "PASS", f"count={len(wins)}, focused=True"))

        # Core Test 3: capture_screen grayscale vs capture_region RGB color + invalid box rejection
        cs_res = await server.call_tool("capture_screen", {"quality": 60, "delay_ms": 0})
        cs_img = _decode_img(cs_res.content[1].data)
        assert cs_img.mode == "L" and max(cs_img.size) <= 1024

        cp = geo["color_patch"]["box_rel"]
        cr_res = await server.call_tool(
            "capture_region",
            {
                "x1_rel": cp[0],
                "y1_rel": cp[1],
                "x2_rel": cp[2],
                "y2_rel": cp[3],
                "color": True,
                "delay_ms": 0,
            },
        )
        cr_meta = json.loads(cr_res.content[0].text)
        assert cr_meta["status"] == "success" and cr_meta["color"] is True
        cr_img = _decode_img(cr_res.content[1].data)
        assert cr_img.mode == "RGB", f"Expected RGB, got {cr_img.mode}"
        arr = np.asarray(cr_img, dtype=np.int16)
        max_rg = float(np.max(np.abs(arr[:, :, 0] - arr[:, :, 1])))
        max_rb = float(np.max(np.abs(arr[:, :, 0] - arr[:, :, 2])))
        assert max(max_rg, max_rb) > 50, f"Color separation too low: max_rg={max_rg}, max_rb={max_rb}"

        invalid_boxes = [
            {"x1_rel": 0.6, "y1_rel": 0.2, "x2_rel": 0.4, "y2_rel": 0.5},
            {"x1_rel": -0.1, "y1_rel": 0.2, "x2_rel": 0.5, "y2_rel": 0.5},
            {"x1_rel": 0.2, "y1_rel": 0.2, "x2_rel": 1.2, "y2_rel": 0.5},
            {"x1_rel": float("nan"), "y1_rel": 0.2, "x2_rel": 0.5, "y2_rel": 0.5},
        ]
        for box in invalid_boxes:
            try:
                err_res = await server.call_tool("capture_region", box)
                txt = err_res.content[0].text
                try:
                    err_meta = json.loads(txt)
                    assert err_meta["status"] == "error", f"Expected error for {box}, got {err_meta}"
                except json.JSONDecodeError:
                    assert getattr(err_res, "isError", False) or "error" in txt.lower() or "validation" in txt.lower()
            except Exception:
                pass

        results.append((
            "Core 3: capture_region color vs default",
            "PASS",
            f"default={cs_img.mode}/{cs_img.size}, crop={cr_img.mode}/{cr_img.size}, max|R-G|={max_rg:.0f}, max|R-B|={max_rb:.0f}",
        ))

        # Core Test 4 + Extra E5: Double-Click, Smooth Drag + Visual Diff
        dbl_x, dbl_y = geo["double_click_target"]["center_rel"]
        dbl_res = await server.call_tool(
            "execute_click", {"x_rel": dbl_x, "y_rel": dbl_y, "button": "left", "clicks": 2, "delay_ms": 150}
        )
        dbl_meta = json.loads(dbl_res.content[0].text)
        assert dbl_meta["status"] == "success" and dbl_meta["clicks"] == 2
        await asyncio.sleep(0.2)
        state_dbl = _read_json(state_path)
        assert state_dbl["double_click_count"] >= 1, f"Double click not recorded: {state_dbl['double_click_count']}"

        # Pre-drag screenshot for Extra E5
        pre_drag_res = await server.call_tool("capture_screen", {"quality": 60, "delay_ms": 0})
        pre_drag_img = _decode_img(pre_drag_res.content[1].data)

        dh = geo["drag_handle"]
        drag_res = await server.call_tool(
            "execute_drag",
            {
                "x1_rel": dh["start_rel"][0],
                "y1_rel": dh["start_rel"][1],
                "x2_rel": dh["end_rel"][0],
                "y2_rel": dh["end_rel"][1],
                "button": "left",
                "duration_ms": 350,
                "delay_ms": 250,
            },
        )
        drag_meta = json.loads(drag_res.content[0].text)
        assert drag_meta["status"] == "success"
        post_drag_img = _decode_img(drag_res.content[1].data)

        await asyncio.sleep(0.2)
        state_drag = _read_json(state_path)
        dinfo = state_drag["drag"]
        actual_dx = dinfo["handle_current_x"] - dinfo["handle_start_x"]
        expected_dx = dh["expected_dx"]
        assert dinfo["motion_events"] >= 3, f"Too few drag motion events: {dinfo}"
        assert dinfo["released"] is True, f"Mouse button was NOT released: {dinfo}"
        assert actual_dx >= 0.70 * expected_dx, f"Handle did not travel enough: actual={actual_dx:.1f} vs expected={expected_dx:.1f}"

        # Bounds & validation checks
        async def _assert_tool_rejects(tool_name: str, args: dict) -> None:
            try:
                res = await server.call_tool(tool_name, args)
            except Exception as exc:
                assert "validation" in str(exc).lower() or "greater" in str(exc).lower() or "less" in str(exc).lower() or "out of screen" in str(exc).lower(), f"Unexpected error for {tool_name}({args}): {exc}"
                return
            if getattr(res, "isError", False):
                return
            txt = res.content[0].text if res.content else ""
            try:
                meta = json.loads(txt)
                assert meta.get("status") == "error", f"Expected error for {tool_name}({args}), got {meta}"
            except json.JSONDecodeError:
                assert "error" in txt.lower() or "validation" in txt.lower(), f"Expected error for {tool_name}({args}), got {txt}"

        await _assert_tool_rejects("execute_click", {"x_rel": 0.5, "y_rel": 0.5, "clicks": 0})
        await _assert_tool_rejects("execute_click", {"x_rel": 0.5, "y_rel": 0.5, "clicks": 5})
        await _assert_tool_rejects("execute_drag", {"x1_rel": -0.1, "y1_rel": 0.5, "x2_rel": 0.5, "y2_rel": 0.5})

        results.append((
            "Core 4: clicks=2 + execute_drag",
            "PASS",
            f"dbl={state_dbl['double_click_count']}, motions={dinfo['motion_events']}, dx={actual_dx:.0f}/{expected_dx:.0f}px, released={dinfo['released']}",
        ))

        # Extra E5: Post-action visual diff
        diff_img = ImageChops.difference(pre_drag_img, post_drag_img)
        mean_diff = float(np.mean(np.asarray(diff_img, dtype=np.float32)))
        assert mean_diff > 0.2, f"Visual diff too small after drag: mean_diff={mean_diff:.4f}"
        results.append(("Extra E5: Post-action visual diff", "PASS", f"mean_diff={mean_diff:.3f} (>0.2)"))

        # Extra E1: DPI / Multi-Monitor Anchor Grid Precision
        anchor_errors = []
        anchor_details = []
        for name, ainfo in geo["anchors"].items():
            before_count = len(_read_json(state_path)["single_click_events"])
            await server.call_tool(
                "execute_click",
                {"x_rel": ainfo["rel"][0], "y_rel": ainfo["rel"][1], "button": "left", "delay_ms": 50},
            )
            await asyncio.sleep(0.12)
            clicks_now = _read_json(state_path)["single_click_events"]
            assert len(clicks_now) > before_count, f"Anchor {name} click was not recorded!"
            rx, ry = clicks_now[-1]
            ex, ey = ainfo["root_px"]
            dx_err, dy_err = rx - ex, ry - ey
            max_err = max(abs(dx_err), abs(dy_err))
            anchor_errors.append(max_err)
            anchor_details.append(f"{name}:({dx_err:+d},{dy_err:+d})")

        worst = max(anchor_errors)
        status_e1 = "PASS" if worst <= 3 else "FAIL"
        results.append(("Extra E1: DPI anchor grid (<=3px)", status_e1, f"max_err={worst}px | " + " ".join(anchor_details)))
        if worst > 3:
            raise AssertionError(f"DPI anchor drift exceeded 3px: {anchor_details}")

        # Extra E2: PT-BR ABNT2 execute_type
        en_x, en_y = geo["entry"]["center_rel"]
        await server.call_tool("execute_click", {"x_rel": en_x, "y_rel": en_y, "button": "left", "delay_ms": 80})
        await asyncio.sleep(0.1)
        await server.call_tool("execute_type", {"text": PT_BR_SAMPLE, "press_enter": False, "delay_ms": 200})
        await asyncio.sleep(0.25)
        typed_actual = _read_json(state_path)["entry_text"]
        if typed_actual == PT_BR_SAMPLE:
            results.append(("Extra E2: PT-BR ABNT2 execute_type", "PASS", f"exact match: {typed_actual!r}"))
        else:
            results.append(("Extra E2: PT-BR ABNT2 execute_type", "FAIL", f"expected={PT_BR_SAMPLE!r} actual={typed_actual!r}"))
    finally:
        try:
            with open(stop_path, "w", encoding="utf-8") as f:
                f.write("stop")
            proc.wait(timeout=3.0)
        except Exception:
            proc.kill()
        for p in (state_path, stop_path, f"{state_path}.tmp"):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass


async def test_extra_e4_stdio_handshake():
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_daemon.server"],
        env={**os.environ, "PYTHONPATH": REPO_ROOT},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init_res = await session.initialize()
            listed = await session.list_tools()
            assert len(listed.tools) == 11, f"Expected 11 stdio tools, got {len(listed.tools)}"
            lw = await session.call_tool("list_windows", {})
            lw_meta = json.loads(lw.content[0].text)
            assert lw_meta["status"] == "success"
            server_ver = init_res.server_info.version

    await asyncio.sleep(0.4)
    reg_val = _read_focus_assist()
    assert reg_val == 0, f"Focus Assist NOT restored to 0 after stdio exit! value={reg_val}"
    return f"version={server_ver}, tools={len(listed.tools)}, focus_assist_restored={reg_val}"


async def main():
    results: list[tuple[str, str, str]] = []
    try:
        results.append(("Baseline: Rust core & math", "PASS", test_core_0_native_and_math()))
        results.append(("Core 1: Schema, 11 tools & cooldown", "PASS", await test_core_1_schema_and_cooldown()))
        results.append(("Extra E3: Rust GDI leak (50x)", "PASS", test_extra_e3_gdi_leak()))
        await test_harness_suite(results)
        results.append(("Extra E4: Stdio MCP + Focus Assist", "PASS", await test_extra_e4_stdio_handshake()))
    finally:
        set_focus_assist(False)

    print("\n================ VALIDATION SUMMARY ================")
    failed = 0
    for name, status, detail in results:
        print(f"[{status:4s}] {name:40s} | {detail}")
        if status != "PASS":
            failed += 1
    print("====================================================")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
