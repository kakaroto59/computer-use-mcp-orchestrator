import asyncio
import atexit
import base64
from io import BytesIO
import json
import logging
import sys
import time
from typing import Annotated, Literal
import winreg

import numpy as np
from mcp.server.mcpserver import MCPServer
from mcp.types import ImageContent, TextContent
from PIL import Image
from pydantic import Field
import actuator_core

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s [%(name)s]: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("mcp_daemon")


def set_focus_assist(enable: bool) -> None:
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings",
            0,
            winreg.KEY_SET_VALUE,
        )
        value = 2 if enable else 0  # 2 = Alarms only (suppresses toast notifications)
        winreg.SetValueEx(
            key, "NOC_GLOBAL_SETTING_TOASTS_LEVEL", 0, winreg.REG_DWORD, value
        )
        winreg.CloseKey(key)
    except Exception:
        pass


set_focus_assist(True)
atexit.register(lambda: set_focus_assist(False))

MIN_TOOL_COOLDOWN = 0.35
last_tool_execution = 0.0


async def apply_cpu_cooldown() -> None:
    global last_tool_execution
    now = time.time()
    elapsed = now - last_tool_execution
    if elapsed < MIN_TOOL_COOLDOWN:
        await asyncio.sleep(MIN_TOOL_COOLDOWN - elapsed)
    last_tool_execution = time.time()


LATENCY_CAPTURE_MS = 100
LATENCY_TYPE_MS = 200
LATENCY_KEY_MS = 300
LATENCY_SCROLL_MS = 350
LATENCY_CLICK_MS = 500
LATENCY_HOTKEY_MS = 600

_last_screen_dims: np.ndarray | None = None

server = MCPServer(
    name="ComputerUseActuator",
    instructions="OS automation via normalized coordinates [0.0, 1.0].",
    version="0.5.0",
)


def process_screenshot_for_llm(
    raw_img_bytes: bytes,
    *,
    max_dim: int = 1024,
    color: bool = False,
    quality: int = 60,
    crop_box: tuple[int, int, int, int] | None = None,
) -> str:
    """Crop (optional), downscale to max_dim, convert to grayscale or RGB, and encode as JPEG Base64."""
    with Image.open(BytesIO(raw_img_bytes)) as img:
        if crop_box is not None:
            img = img.crop(crop_box)
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        img = img.convert("RGB" if color else "L")
        buffer = BytesIO()
        img.save(buffer, format="JPEG", quality=max(1, min(100, quality)), optimize=True)
        return base64.b64encode(buffer.getvalue()).decode("utf-8")


def _capture_optimized_b64(
    format: str = "jpeg",
    quality: int = 75,
    *,
    max_dim: int = 1024,
    color: bool = False,
    out_quality: int = 60,
    crop_box: tuple[int, int, int, int] | None = None,
) -> str:
    """Capture screen via Rust GIL-free call and apply LLM token optimization."""
    raw_quality = 95 if (crop_box is not None or color) else max(1, min(100, quality))
    if hasattr(actuator_core, "get_screenshot_raw"):
        raw_bytes = bytes(actuator_core.get_screenshot_raw(format, raw_quality))
    else:
        b64_raw = actuator_core.get_screenshot(format, raw_quality)
        raw_bytes = base64.b64decode(b64_raw)
    return process_screenshot_for_llm(
        raw_bytes,
        max_dim=max_dim,
        color=color,
        quality=out_quality,
        crop_box=crop_box,
    )


def _get_screen_dims() -> tuple[int, int]:
    global _last_screen_dims
    w, h = actuator_core.get_screen_dimensions()
    _last_screen_dims = np.array([w, h], dtype=np.float64)
    return int(w), int(h)


def _norm_to_pixel(x_rel: float, y_rel: float) -> tuple[int, int, int, int]:
    coords_rel = np.array([x_rel, y_rel], dtype=np.float64)
    if np.any(np.isnan(coords_rel)) or np.any((coords_rel < 0.0) | (coords_rel > 1.0)):
        raise ValueError(
            f"Normalized coordinates ({x_rel}, {y_rel}) out of screen bounds [0.0, 1.0]"
        )

    w, h = _get_screen_dims()
    dims = np.array([w, h], dtype=np.float64)
    px = np.clip(np.rint(dims * coords_rel), 0, dims - 1).astype(int)
    return int(px[0]), int(px[1]), w, h


async def _get_feedback_payload(
    action: str,
    extra_meta: dict,
    delay_ms: int = LATENCY_CLICK_MS,
    quality: int = 75,
) -> list:
    if delay_ms > 0:
        await asyncio.sleep(delay_ms / 1000.0)

    try:
        width, height = _get_screen_dims()
        screenshot_b64 = _capture_optimized_b64("jpeg", quality)
        meta = {
            "status": "success",
            "action": action,
            "screen_width": width,
            "screen_height": height,
            "delay_ms": delay_ms,
            **extra_meta,
        }
        return [
            TextContent(type="text", text=json.dumps(meta, separators=(",", ":"))),
            ImageContent(
                type="image",
                data=screenshot_b64,
                mime_type="image/jpeg",
            ),
        ]
    except Exception as exc:
        logger.error(f"Feedback capture failed: {exc}", exc_info=True)
        error_meta = {
            "status": "partial_success",
            "action": action,
            "error": str(exc),
            **extra_meta,
        }
        return [TextContent(type="text", text=json.dumps(error_meta, separators=(",", ":")))]


@server.tool()
async def capture_screen(
    format: Literal["jpeg", "png"] = "jpeg",
    quality: int = 75,
    delay_ms: int = LATENCY_CAPTURE_MS,
    color: bool = False,
) -> list:
    """Capture screen"""
    await apply_cpu_cooldown()
    logger.info(
        f"Tool call: capture_screen(format={format}, quality={quality}, color={color})"
    )
    if delay_ms > 0:
        await asyncio.sleep(delay_ms / 1000.0)

    try:
        width, height = _get_screen_dims()
        out_quality = max(60, min(95, quality)) if color else 60
        b64 = _capture_optimized_b64(
            format,
            quality,
            color=color,
            out_quality=out_quality,
        )
        meta = {
            "status": "success",
            "action": "capture_screen",
            "screen_width": width,
            "screen_height": height,
            "color": color,
        }
        return [
            TextContent(type="text", text=json.dumps(meta, separators=(",", ":"))),
            ImageContent(type="image", data=b64, mime_type="image/jpeg"),
        ]
    except Exception as exc:
        logger.error(f"capture_screen failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "capture_screen", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


@server.tool()
async def capture_region(
    x1_rel: Annotated[float, Field(description="Left X [0.0, 1.0]")],
    y1_rel: Annotated[float, Field(description="Top Y [0.0, 1.0]")],
    x2_rel: Annotated[float, Field(description="Right X [0.0, 1.0]")],
    y2_rel: Annotated[float, Field(description="Bottom Y [0.0, 1.0]")],
    color: bool = True,
    max_dim: int = 1024,
    quality: int = 80,
    delay_ms: int = LATENCY_CAPTURE_MS,
) -> list:
    """Capture cropped screen region [0.0, 1.0] (color by default for sharp inspection)"""
    await apply_cpu_cooldown()
    logger.info(
        f"Tool call: capture_region(({x1_rel},{y1_rel})->({x2_rel},{y2_rel}), color={color})"
    )
    if delay_ms > 0:
        await asyncio.sleep(delay_ms / 1000.0)

    try:
        box = np.array([x1_rel, y1_rel, x2_rel, y2_rel], dtype=np.float64)
        if not np.all(np.isfinite(box)) or np.any((box < 0.0) | (box > 1.0)):
            raise ValueError(
                f"Normalized region ({x1_rel}, {y1_rel}, {x2_rel}, {y2_rel}) out of screen bounds [0.0, 1.0]"
            )
        if x1_rel >= x2_rel or y1_rel >= y2_rel:
            raise ValueError(
                f"Invalid region ({x1_rel}, {y1_rel}, {x2_rel}, {y2_rel}): require x1 < x2 and y1 < y2"
            )

        width, height = _get_screen_dims()
        px1 = int(np.clip(np.floor(x1_rel * width), 0, width - 1))
        py1 = int(np.clip(np.floor(y1_rel * height), 0, height - 1))
        px2 = int(np.clip(np.ceil(x2_rel * width), px1 + 1, width))
        py2 = int(np.clip(np.ceil(y2_rel * height), py1 + 1, height))

        eff_max_dim = max(64, min(2048, int(max_dim)))
        eff_quality = max(1, min(95, int(quality)))
        b64 = _capture_optimized_b64(
            "jpeg",
            95,
            max_dim=eff_max_dim,
            color=color,
            out_quality=eff_quality,
            crop_box=(px1, py1, px2, py2),
        )
        meta = {
            "status": "success",
            "action": "capture_region",
            "screen_width": width,
            "screen_height": height,
            "region_rel": [x1_rel, y1_rel, x2_rel, y2_rel],
            "region_px": [px1, py1, px2, py2],
            "color": color,
        }
        return [
            TextContent(type="text", text=json.dumps(meta, separators=(",", ":"))),
            ImageContent(type="image", data=b64, mime_type="image/jpeg"),
        ]
    except ValueError as val_err:
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "capture_region", "message": str(val_err)},
                    separators=(",", ":"),
                ),
            )
        ]
    except Exception as exc:
        logger.error(f"capture_region failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "capture_region", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


@server.tool()
async def execute_click(
    x_rel: Annotated[float, Field(description="X [0.0, 1.0]")],
    y_rel: Annotated[float, Field(description="Y [0.0, 1.0]")],
    button: Literal["left", "right", "middle"] = "left",
    clicks: Annotated[
        int, Field(default=1, ge=1, le=2, description="Number of clicks (1 or 2)")
    ] = 1,
    delay_ms: int = LATENCY_CLICK_MS,
) -> list:
    """Click at relative coordinates [0.0, 1.0]"""
    await apply_cpu_cooldown()
    logger.info(
        f"Tool call: execute_click(x_rel={x_rel}, y_rel={y_rel}, button={button}, clicks={clicks})"
    )
    try:
        if clicks not in (1, 2):
            raise ValueError(f"Invalid clicks={clicks}: only 1 or 2 supported")
        x, y, _, _ = _norm_to_pixel(x_rel, y_rel)
        actuator_core.click_at(x, y, button)
        if clicks == 2:
            await asyncio.sleep(0.06)
            actuator_core.click_at(x, y, button)
        return await _get_feedback_payload(
            action="execute_click",
            extra_meta={
                "clicked_rel": [x_rel, y_rel],
                "clicked_coords": [x, y],
                "button": button,
                "clicks": clicks,
            },
            delay_ms=delay_ms,
        )
    except ValueError as val_err:
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_click", "message": str(val_err)},
                    separators=(",", ":"),
                ),
            )
        ]
    except Exception as exc:
        logger.error(f"execute_click failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_click", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


@server.tool()
async def execute_drag(
    x1_rel: Annotated[float, Field(description="Start X [0.0, 1.0]")],
    y1_rel: Annotated[float, Field(description="Start Y [0.0, 1.0]")],
    x2_rel: Annotated[float, Field(description="End X [0.0, 1.0]")],
    y2_rel: Annotated[float, Field(description="End Y [0.0, 1.0]")],
    button: Literal["left", "right", "middle"] = "left",
    duration_ms: int = 300,
    delay_ms: int = LATENCY_CLICK_MS,
) -> list:
    """Drag mouse smoothly between normalized coordinates [0.0, 1.0]"""
    await apply_cpu_cooldown()
    logger.info(
        f"Tool call: execute_drag(({x1_rel},{y1_rel})->({x2_rel},{y2_rel}), button={button}, duration_ms={duration_ms})"
    )
    try:
        if not (20 <= duration_ms <= 5000):
            raise ValueError(
                f"Invalid duration_ms={duration_ms}: must be between 20 and 5000"
            )
        x1, y1, _, _ = _norm_to_pixel(x1_rel, y1_rel)
        x2, y2, _, _ = _norm_to_pixel(x2_rel, y2_rel)
        steps = max(5, min(60, duration_ms // 20))
        actuator_core.drag_drop(x1, y1, x2, y2, button, duration_ms, steps)
        return await _get_feedback_payload(
            action="execute_drag",
            extra_meta={
                "from_rel": [x1_rel, y1_rel],
                "to_rel": [x2_rel, y2_rel],
                "from_coords": [x1, y1],
                "to_coords": [x2, y2],
                "button": button,
                "duration_ms": duration_ms,
            },
            delay_ms=delay_ms,
        )
    except ValueError as val_err:
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_drag", "message": str(val_err)},
                    separators=(",", ":"),
                ),
            )
        ]
    except Exception as exc:
        logger.error(f"execute_drag failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_drag", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


@server.tool()
async def execute_type(
    text: str,
    press_enter: bool = False,
    delay_ms: int = LATENCY_TYPE_MS,
) -> list:
    """Type string"""
    await apply_cpu_cooldown()
    logger.info(f"Tool call: execute_type(len={len(text)}, press_enter={press_enter})")
    try:
        actuator_core.type_text(text)
        if press_enter:
            actuator_core.press_key("enter")
            effective_delay = max(delay_ms, LATENCY_CLICK_MS)
        else:
            effective_delay = delay_ms

        return await _get_feedback_payload(
            action="execute_type",
            extra_meta={"typed_length": len(text), "press_enter": press_enter},
            delay_ms=effective_delay,
        )
    except Exception as exc:
        logger.error(f"execute_type failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_type", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


@server.tool()
async def execute_press_key(
    key: str,
    delay_ms: int = LATENCY_KEY_MS,
) -> list:
    """Press single key"""
    await apply_cpu_cooldown()
    logger.info(f"Tool call: execute_press_key(key={key})")
    try:
        actuator_core.press_key(key)
        return await _get_feedback_payload(
            action="execute_press_key",
            extra_meta={"pressed_key": key},
            delay_ms=delay_ms,
        )
    except Exception as exc:
        logger.error(f"execute_press_key failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_press_key", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


@server.tool()
async def execute_hotkey(
    keys: list[str],
    delay_ms: int = LATENCY_HOTKEY_MS,
) -> list:
    """Press key combination"""
    await apply_cpu_cooldown()
    logger.info(f"Tool call: execute_hotkey(keys={keys})")
    try:
        actuator_core.hotkey(keys)
        return await _get_feedback_payload(
            action="execute_hotkey",
            extra_meta={"hotkey": keys},
            delay_ms=delay_ms,
        )
    except Exception as exc:
        logger.error(f"execute_hotkey failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_hotkey", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


@server.tool()
async def execute_scroll(
    direction: Literal["up", "down", "left", "right"] = "down",
    amount: int = 3,
    delay_ms: int = LATENCY_SCROLL_MS,
) -> list:
    """Scroll mouse wheel"""
    await apply_cpu_cooldown()
    logger.info(f"Tool call: execute_scroll(direction={direction}, amount={amount})")
    try:
        actuator_core.scroll(direction, amount)
        return await _get_feedback_payload(
            action="execute_scroll",
            extra_meta={"direction": direction, "amount": amount},
            delay_ms=delay_ms,
        )
    except Exception as exc:
        logger.error(f"execute_scroll failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_scroll", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


@server.tool()
async def execute_move(
    x_rel: Annotated[float, Field(description="X [0.0, 1.0]")],
    y_rel: Annotated[float, Field(description="Y [0.0, 1.0]")],
) -> list:
    """Move cursor to relative coordinates [0.0, 1.0]"""
    await apply_cpu_cooldown()
    logger.info(f"Tool call: execute_move(x_rel={x_rel}, y_rel={y_rel})")
    try:
        x, y, _, _ = _norm_to_pixel(x_rel, y_rel)
        actuator_core.mouse_move(x, y)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "status": "success",
                        "action": "execute_move",
                        "cursor_rel": [x_rel, y_rel],
                        "cursor_coords": [x, y],
                    },
                    separators=(",", ":"),
                ),
            )
        ]
    except ValueError as val_err:
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_move", "message": str(val_err)},
                    separators=(",", ":"),
                ),
            )
        ]
    except Exception as exc:
        logger.error(f"execute_move failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "execute_move", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


@server.tool()
async def manage_window(
    title_substring: Annotated[
        str,
        Field(
            description="Specific active tab or document title substring (NEVER use generic browser names like 'Chrome')"
        ),
    ],
) -> str:
    """
    Brings a specific window to the foreground and maximizes it based on a substring of its title.
    Use this BEFORE taking a screenshot if the target application is not focused or is covered by another window.
    STRICT RULE: NEVER pass generic browser names like "Chrome" when targeting a web page; ALWAYS pass the specific active tab or document title (e.g., manage_window("Wikipedia"), manage_window("Dashboard"), manage_window("Notepad")).
    """
    await apply_cpu_cooldown()
    logger.info(f"Tool call: manage_window(title_substring={title_substring!r})")
    try:
        found = actuator_core.focus_window(title_substring)
        if found:
            return f"Window containing '{title_substring}' brought to foreground and maximized."
        return f"No visible window matching '{title_substring}' was found."
    except Exception as e:
        return f"Error managing window: {str(e)}"


@server.tool()
async def list_windows() -> list:
    """List titles of visible desktop windows in Z-order"""
    await apply_cpu_cooldown()
    logger.info("Tool call: list_windows()")
    try:
        windows = actuator_core.list_windows()
        meta = {
            "status": "success",
            "action": "list_windows",
            "count": len(windows),
            "windows": windows,
        }
        return [
            TextContent(
                type="text",
                text=json.dumps(meta, ensure_ascii=False, separators=(",", ":")),
            )
        ]
    except Exception as exc:
        logger.error(f"list_windows failed: {exc}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {"status": "error", "action": "list_windows", "message": str(exc)},
                    separators=(",", ":"),
                ),
            )
        ]


def main():
    logger.info("Starting Computer Use MCP Server v0.5.0 on stdio transport...")
    try:
        server.run(transport="stdio")
    finally:
        set_focus_assist(False)


if __name__ == "__main__":
    main()
