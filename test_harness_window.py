"""DPI-aware Tkinter sandbox harness for computer-use-actuator v0.5.0 validation."""
import ctypes
import json
import os
import sys
import tkinter as tk

HARNESS_TITLE = "CUA_TEST_HARNESS_050"

# Set Per-Monitor DPI Aware V2 BEFORE creating Tk root so coords match Win32 physical pixels.
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def get_virtual_screen_metrics():
    user32 = ctypes.windll.user32
    ox = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
    oy = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
    vw = user32.GetSystemMetrics(78)  # SM_CXVIRTUALSCREEN
    vh = user32.GetSystemMetrics(79)  # SM_CYVIRTUALSCREEN
    return ox, oy, vw, vh


def atomic_write_json(path: str, data: dict) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def main():
    if len(sys.argv) < 3:
        print("Usage: test_harness_window.py <state_json_path> <stop_sentinel_path>")
        sys.exit(2)

    state_path = sys.argv[1]
    stop_path = sys.argv[2]

    root = tk.Tk()
    root.title(HARNESS_TITLE)
    root.configure(bg="#1e1e1e")
    root.state("zoomed")
    root.update_idletasks()

    ox, oy, vw, vh = get_virtual_screen_metrics()

    def to_rel(px: float, py: float) -> list[float]:
        return [round((px - ox) / vw, 6), round((py - oy) / vh, 6)]

    canvas = tk.Canvas(root, bg="#252526", highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    entry_var = tk.StringVar()
    entry = tk.Entry(
        root,
        textvariable=entry_var,
        font=("Segoe UI", 16),
        bg="#ffffff",
        fg="#000000",
        relief="solid",
        bd=2,
    )

    state = {
        "ready": False,
        "title": HARNESS_TITLE,
        "virtual_screen": {"ox": ox, "oy": oy, "vw": vw, "vh": vh},
        "double_click_count": 0,
        "single_click_events": [],
        "drag": {
            "pressed": False,
            "motion_events": 0,
            "released": False,
            "start_root": None,
            "end_root": None,
            "handle_start_x": 0.0,
            "handle_current_x": 0.0,
        },
        "entry_text": "",
        "geometry": {},
    }

    handle_state = {"dragging": False, "dx": 0.0, "dy": 0.0, "bbox": (0, 0, 0, 0)}

    def persist_state():
        state["entry_text"] = entry_var.get()
        atomic_write_json(state_path, state)

    def build_layout():
        root.update_idletasks()
        cw = canvas.winfo_width()
        ch = canvas.winfo_height()
        if cw < 300 or ch < 300:
            root.after(100, build_layout)
            return

        canvas.delete("all")
        crx = canvas.winfo_rootx()
        cry = canvas.winfo_rooty()

        # Header label
        canvas.create_text(
            cw * 0.5,
            ch * 0.06,
            text=HARNESS_TITLE,
            fill="#ffffff",
            font=("Segoe UI", 18, "bold"),
        )

        # 1. Color Patch (Pure Red, Green, Blue bars)
        px1, py1 = int(cw * 0.20), int(ch * 0.18)
        px2, py2 = int(cw * 0.47), int(ch * 0.36)
        third = (px2 - px1) // 3
        canvas.create_rectangle(px1, py1, px1 + third, py2, fill="#ff0000", outline="")
        canvas.create_rectangle(
            px1 + third, py1, px1 + 2 * third, py2, fill="#00ff00", outline=""
        )
        canvas.create_rectangle(px1 + 2 * third, py1, px2, py2, fill="#0000ff", outline="")

        # 2. Double-Click Target
        dx1, dy1 = int(cw * 0.53), int(ch * 0.18)
        dx2, dy2 = int(cw * 0.80), int(ch * 0.36)
        canvas.create_rectangle(
            dx1, dy1, dx2, dy2, fill="#2d7d46", outline="#ffffff", width=3, tags=("dbl_target",)
        )
        canvas.create_text(
            (dx1 + dx2) / 2,
            (dy1 + dy2) / 2,
            text="DOUBLE-CLICK TARGET",
            fill="#ffffff",
            font=("Segoe UI", 16, "bold"),
            tags=("dbl_target",),
        )

        # 3. Draggable Handle inside horizontal track
        tx1, ty1 = int(cw * 0.20), int(ch * 0.60)
        tx2, ty2 = int(cw * 0.80), int(ch * 0.72)
        canvas.create_rectangle(tx1, ty1, tx2, ty2, fill="#3c3c3c", outline="#888888", width=2)
        h_size = min(int((ty2 - ty1) * 0.82), 80)
        hy_center = (ty1 + ty2) / 2
        hx1 = tx1 + 20
        hx2 = hx1 + h_size
        hy1 = hy_center - h_size / 2
        hy2 = hy_center + h_size / 2
        handle_id = canvas.create_rectangle(
            hx1, hy1, hx2, hy2, fill="#ff9800", outline="#ffffff", width=3, tags=("drag_handle",)
        )
        drag_target_x = tx2 - 20 - h_size / 2
        handle_start_cx = (hx1 + hx2) / 2
        handle_state["handle_id"] = handle_id
        handle_state["track_bounds"] = (tx1, ty1, tx2, ty2)
        handle_state["h_size"] = h_size
        state["drag"]["handle_start_x"] = handle_start_cx
        state["drag"]["handle_current_x"] = handle_start_cx

        # Target zone indicator on right side of track
        canvas.create_rectangle(
            tx2 - h_size - 20,
            hy1,
            tx2 - 20,
            hy2,
            fill="",
            outline="#00e676",
            width=2,
            dash=(6, 4),
        )

        # 4. 5 DPI Anchor Targets (4 corners + exact center)
        anchor_defs = {
            "TL": (int(cw * 0.08), int(ch * 0.12)),
            "TR": (int(cw * 0.92), int(ch * 0.12)),
            "BL": (int(cw * 0.08), int(ch * 0.88)),
            "BR": (int(cw * 0.92), int(ch * 0.88)),
            "C": (int(cw * 0.50), int(ch * 0.50)),
        }
        anchors_geo = {}
        for name, (ax, ay) in anchor_defs.items():
            r = 12
            canvas.create_oval(ax - r, ay - r, ax + r, ay + r, outline="#00ffff", width=2)
            canvas.create_line(ax - 18, ay, ax + 18, ay, fill="#00ffff", width=1)
            canvas.create_line(ax, ay - 18, ax, ay + 18, fill="#00ffff", width=1)
            canvas.create_text(ax, ay - 24, text=name, fill="#00ffff", font=("Segoe UI", 10, "bold"))
            root_ax = crx + ax
            root_ay = cry + ay
            anchors_geo[name] = {
                "root_px": [root_ax, root_ay],
                "rel": to_rel(root_ax, root_ay),
            }

        # 5. Text Entry placed via place() in lower band
        ex = int(cw * 0.22)
        ey = int(ch * 0.77)
        ew = int(cw * 0.56)
        eh = 46
        entry.place(x=ex, y=ey, width=ew, height=eh)
        root.update_idletasks()
        erx = entry.winfo_rootx() + entry.winfo_width() / 2
        ery = entry.winfo_rooty() + entry.winfo_height() / 2

        def on_canvas_click(event):
            state["single_click_events"].append([event.x_root, event.y_root])
            persist_state()

        def on_dbl_click(event):
            state["double_click_count"] += 1
            persist_state()

        def on_drag_start(event):
            handle_state["dragging"] = True
            coords = canvas.coords(handle_state["handle_id"])
            cx = (coords[0] + coords[2]) / 2
            cy = (coords[1] + coords[3]) / 2
            handle_state["dx"] = cx - event.x
            handle_state["dy"] = cy - event.y
            state["drag"]["pressed"] = True
            state["drag"]["released"] = False
            state["drag"]["motion_events"] = 0
            state["drag"]["start_root"] = [event.x_root, event.y_root]
            persist_state()

        def on_drag_motion(event):
            if not handle_state["dragging"]:
                return
            tx1_, ty1_, tx2_, ty2_ = handle_state["track_bounds"]
            half = handle_state["h_size"] / 2
            new_cx = max(tx1_ + half + 4, min(tx2_ - half - 4, event.x + handle_state["dx"]))
            cy = (ty1_ + ty2_) / 2
            canvas.coords(
                handle_state["handle_id"],
                new_cx - half,
                cy - half,
                new_cx + half,
                cy + half,
            )
            state["drag"]["motion_events"] += 1
            state["drag"]["handle_current_x"] = new_cx
            state["drag"]["end_root"] = [event.x_root, event.y_root]

        def on_drag_release(event):
            if not handle_state["dragging"]:
                return
            handle_state["dragging"] = False
            state["drag"]["released"] = True
            state["drag"]["end_root"] = [event.x_root, event.y_root]
            persist_state()

        canvas.bind("<Button-1>", on_canvas_click)
        canvas.tag_bind("dbl_target", "<Double-Button-1>", on_dbl_click)
        canvas.tag_bind("drag_handle", "<ButtonPress-1>", on_drag_start)
        canvas.tag_bind("drag_handle", "<B1-Motion>", on_drag_motion)
        canvas.tag_bind("drag_handle", "<ButtonRelease-1>", on_drag_release)
        entry.bind("<KeyRelease>", lambda _e: persist_state())

        cp_tl_rel = to_rel(crx + px1, cry + py1)
        cp_br_rel = to_rel(crx + px2, cry + py2)
        dbl_cx, dbl_cy = crx + (dx1 + dx2) / 2, cry + (dy1 + dy2) / 2
        ds_rx, ds_ry = crx + handle_start_cx, cry + hy_center
        de_rx, de_ry = crx + drag_target_x, cry + hy_center

        state["geometry"] = {
            "window_px": [crx, cry, crx + cw, cry + ch],
            "color_patch": {
                "box_px": [crx + px1, cry + py1, crx + px2, cry + py2],
                "box_rel": [cp_tl_rel[0], cp_tl_rel[1], cp_br_rel[0], cp_br_rel[1]],
            },
            "double_click_target": {
                "center_px": [dbl_cx, dbl_cy],
                "center_rel": to_rel(dbl_cx, dbl_cy),
            },
            "drag_handle": {
                "start_px": [ds_rx, ds_ry],
                "end_px": [de_rx, de_ry],
                "start_rel": to_rel(ds_rx, ds_ry),
                "end_rel": to_rel(de_rx, de_ry),
                "expected_dx": drag_target_x - handle_start_cx,
            },
            "entry": {
                "center_px": [erx, ery],
                "center_rel": to_rel(erx, ery),
            },
            "anchors": anchors_geo,
        }
        state["ready"] = True
        persist_state()

    def poll():
        if os.path.exists(stop_path):
            root.destroy()
            return
        if state["ready"] and entry_var.get() != state["entry_text"]:
            persist_state()
        root.after(100, poll)

    root.after(250, build_layout)
    root.after(200, poll)
    root.mainloop()


if __name__ == "__main__":
    main()
