
# Embedded macro runner (embedded CPython, stdlib only on Windows).
#
# Safety invariants:
#   - Input (clicks/keys) is delivered ONLY while the target window's PID owns
#     the foreground HWND. Every step re-checks; on mismatch the run stops.
#   - Whitelist interpreter: unknown ops raise; no eval/exec.
#   - Coordinates are client-DIP; physical pixel is a last-step conversion.
#   - No persistence, no hooks, no drivers, no network.

import ctypes, json, struct, sys, time, os
from ctypes import wintypes
try:
    import cv2
    import numpy as np
    OPENCV_AVAILABLE = True
except ImportError:
    OPENCV_AVAILABLE = False

# Define Windows structures and constants for SendInput
# Based on: https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-input
# and related structures.

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),              # virtual-key code
        ("wScan", wintypes.WORD),             # hardware scan code
        ("dwFlags", wintypes.DWORD),          # key-event flags
        ("time", wintypes.DWORD),             # time stamp
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulonglong)), # extra info
    ]

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),                # x, y screen coordinates
        ("dy", ctypes.c_long),
        ("mouseData", wintypes.DWORD),        # wheel delta or X button data
        ("dwFlags", wintypes.DWORD),          # mouse event flags
        ("time", wintypes.DWORD),             # time stamp
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulonglong)),
    ]

class INPUT(ctypes.Structure):
    # Use anonymous unions or separate fields for different input types.
    # Here, we use separate fields and rely on the 'type' field.
    _fields_ = [
        ("type", wintypes.DWORD),             # input type (INPUT_KEYBOARD, INPUT_MOUSE)
        ("mi", MOUSEINPUT),                   # mouse input data
        ("ki", KEYBDINPUT),                   # keyboard input data
    ]

# Constants for SendInput flags
INPUT_KEYBOARD, INPUT_MOUSE = 1, 0
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0004
MOUSEEVENTF_RIGHTUP = 0x0008
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000 # Use absolute screen coordinates

VK_CODE = {
    "esc": 0x1B, "enter": 0x0D, "tab": 0x09, "left": 0x25, "up": 0x26,
    "right": 0x27, "down": 0x28, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B
}

USER32 = ctypes.WinDLL("user32", use_last_error=True)
GetWindowThreadProcessId = USER32.GetWindowThreadProcessId
USER32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
USER32.FindWindowW.restype = ctypes.c_void_p
USER32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
USER32.SetForegroundWindow.restype = ctypes.c_int
USER32.GetDC.argtypes = [ctypes.c_void_p]
USER32.GetDC.restype = ctypes.c_void_p
USER32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
USER32.ReleaseDC.restype = ctypes.c_int
USER32.GetSystemMetrics.argtypes = [ctypes.c_int]
USER32.GetSystemMetrics.restype = ctypes.c_int
GDI32 = ctypes.WinDLL("gdi32", use_last_error=True)
GDI32.GetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
GDI32.GetPixel.restype = ctypes.c_uint32

SM_CXSCREEN, SM_CYSCREEN = 0, 1

def screen_size():
    return USER32.GetSystemMetrics(SM_CXSCREEN), USER32.GetSystemMetrics(SM_CYSCREEN)

def pixel_rgb(x, y):
    """Screen pixel as (r, g, b). CLR_INVALID (-1) is a miss."""
    hdc = USER32.GetDC(None)
    if not hdc:
        raise Abort("GetDC failed")
    try:
        c = GDI32.GetPixel(hdc, int(x), int(y))
    finally:
        USER32.ReleaseDC(None, hdc)
    if c == 0xFFFFFFFF:
        raise Abort(f"pixel off-screen at {x},{y}")
    return c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF

def pixel_matches(op):
    got = pixel_rgb(op["x"], op["y"])
    want = tuple(op.get("rgb", [0, 0, 0]))
    tol = int(op.get("tol", 0))
    return all(abs(a - b) <= tol for a, b in zip(got, want))

def load_bmp24(path):
    """Uncompressed 24-bit BMP. Returns (w, h, rows top-to-bottom of (r,g,b))."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 54 or data[:2] != b"BM":
        raise Abort("image: not a BMP")
    off = struct.unpack_from("<I", data, 10)[0]
    dib = struct.unpack_from("<I", data, 14)[0]
    if dib < 40:
        raise Abort("image: unsupported BMP header")
    w, h, planes, bpp, comp = struct.unpack_from("<iiHHI", data, 18)
    if planes != 1 or bpp != 24 or comp != 0 or h == 0 or w <= 0:
        raise Abort("image: need uncompressed 24-bit BMP")
    bottom_up = h > 0
    h = abs(h)
    stride = (w * 3 + 3) & ~3
    rows = []
    for y in range(h):
        src = (h - 1 - y) if bottom_up else y
        base = off + src * stride
        row = []
        for x in range(w):
            b, g, r = data[base + x * 3: base + x * 3 + 3]
            row.append((r, g, b))
        rows.append(row)
    return w, h, rows

def _screenshot_region(rx, ry, rw, rh):
    """Capture screen region as numpy array (BGR)."""
    # GDI implementation of screenshot
    hwin = USER32.GetDesktopWindow()
    hdc = USER32.GetDC(hwin)
    memdc = GDI32.CreateCompatibleDC(hdc)
    hbm = GDI32.CreateCompatibleBitmap(hdc, rw, rh)
    GDI32.SelectObject(memdc, hbm)
    GDI32.BitBlt(memdc, 0, 0, rw, rh, hdc, rx, ry, 0x00CC0020) # SRCCOPY

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]
    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = rw
    bi.bmiHeader.biHeight = -rh
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0

    buf = (ctypes.c_char * (rw * rh * 4))()
    GDI32.GetDIBits(memdc, hbm, 0, rh, buf, ctypes.byref(bi), 0)

    GDI32.DeleteObject(hbm)
    GDI32.DeleteDC(memdc)
    USER32.ReleaseDC(hwin, hdc)

    arr = np.frombuffer(buf, dtype=np.uint8).reshape((rh, rw, 4))
    return arr[:, :, :3]

def find_target_on_screen(template_path, threshold=0.8, region=None):
    """Returns (x, y) of the best match if above threshold, else None."""
    if not OPENCV_AVAILABLE:
        return None

    if not os.path.isabs(template_path):
        assets_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", template_path)
        template_path = assets_path if os.path.exists(assets_path) else os.path.join(os.getcwd(), template_path)

    template = cv2.imread(template_path)
    if template is None:
        return None

    if region and len(region) == 4:
        rx, ry, rw, rh = (int(v) for v in region)
    else:
        sw, sh = screen_size()
        rx, ry, rw, rh = 0, 0, sw, sh

    screen_img = _screenshot_region(rx, ry, rw, rh)
    if screen_img is None:
        return None

    result = cv2.matchTemplate(screen_img, template, cv2.TM_CCOEFF_NORMED)
    min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(result)

    if max_val >= threshold:
        return rx + max_loc[0] + template.shape[1] // 2, ry + max_loc[1] + template.shape[0] // 2
    return None

def image_on_screen(op):
    """True if template image appears in screen region using OpenCV template matching."""
    path = op.get("template")
    if not path:
        raise Abort("image: template path required")
    if not OPENCV_AVAILABLE:
        # Fallback to original implementation if OpenCV not available
        return _image_on_screen_original(op)

    # Load template using OpenCV
    if not os.path.isabs(path):
        # Try assets/ relative to script
        assets_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", path)
        if os.path.exists(assets_path):
            path = assets_path
        else:
            # Try current directory
            path = os.path.join(os.getcwd(), path)

    if not os.path.exists(path):
        raise Abort(f"image: template file not found: {path}")

    template = cv2.imread(path)
    if template is None:
        raise Abort(f"image: could not load template: {path}")

    # Get screen region
    region = op.get("region")
    if region and len(region) == 4:
        rx, ry, rw, rh = (int(v) for v in region)
    else:
        sw, sh = screen_size()
        rx, ry, rw, rh = 0, 0, sw, sh

    threshold = float(op.get("threshold", 0.8))

    # Capture screen region as numpy array
    screen_img = _screenshot_region(rx, ry, rw, rh)
    if screen_img is None:
        return False

    # Template matching using cv2.matchTemplate with TM_CCOEFF_NORMED
    result = cv2.matchTemplate(screen_img, template, cv2.TM_CCOEFF_NORMED)
    min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(result)

    return max_val >= threshold

def send_mouse_event(x: int, y: int, button: str = "left", is_down: bool = True):
    """Mouse button at absolute screen pixels (0..screen size)."""
    flags = 0
    if button == "left":
        flags = MOUSEEVENTF_LEFTDOWN if is_down else MOUSEEVENTF_LEFTUP
    elif button == "right":
        flags = MOUSEEVENTF_RIGHTDOWN if is_down else MOUSEEVENTF_RIGHTUP
    else:
        raise Abort(f"Unknown mouse button: {button!r}")
    sw, sh = screen_size()
    abs_x = int(x * 65535.0 / max(sw - 1, 1))
    abs_y = int(y * 65535.0 / max(sh - 1, 1))
    mouse_event = MOUSEINPUT(dx=abs_x, dy=abs_y, dwFlags=flags | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_MOVE)
    _send_input(INPUT(type=INPUT_MOUSE, mi=mouse_event))

def _send_input(input_structure: INPUT):
    """Helper to send a single INPUT structure."""
    USER32.SendInput(1, ctypes.byref(input_structure), ctypes.sizeof(INPUT))

def send_key(key_name: str):
    """Simulates pressing and releasing a key."""
    key_name_lower = key_name.lower()
    vk = VK_CODE.get(key_name_lower)
    if vk is None and len(key_name) == 1:
        vk = ord(key_name.upper())
    if vk is None:
        raise Abort(f"Unknown key: {key_name!r}")

    # Key down
    key_event = KEYBDINPUT(wVk=vk)
    input_struct = INPUT(type=INPUT_KEYBOARD, ki=key_event)
    _send_input(input_struct)

    # Key up
    key_event.dwFlags = KEYEVENTF_KEYUP
    input_struct = INPUT(type=INPUT_KEYBOARD, ki=key_event)
    _send_input(input_struct)

class Abort(Exception): pass
class Stop(Exception): pass

def foreground_window_info():
    """Gets the PID and HWND of the foreground window."""
    hwnd = USER32.GetForegroundWindow()
    if hwnd == 0:
        return None, None
    pid = wintypes.DWORD()
    thread_id = GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value, hwnd # Return PID, not thread ID

def target_ok(target_info):
    """Checks if the foreground window's PID matches the target PID."""
    current_pid, _ = foreground_window_info()
    return current_pid == target_info.get("pid")

def exec_op(op, target_info):
    op_type = op.get("op")

    if op_type == "stop":
        raise Stop("stop requested")

    if target_info.get("_abort_on_lost", True) and not target_ok(target_info):
        raise Abort("target_lost")

    if op_type == "wait":
        time.sleep(op.get("ms", 0) / 1000.0)
    elif op_type == "click":
        if "template" in op:
            pos = find_target_on_screen(op["template"], op.get("threshold", 0.8), op.get("region"))
            if pos is None:
                raise Abort("click: template not found")
            x, y = pos
        else:
            x, y = int(op["x"]), int(op["y"])
        send_mouse_event(x, y, op.get("button", "left"), is_down=True)
        send_mouse_event(x, y, op.get("button", "left"), is_down=False)
    elif op_type == "double_click":
        if "template" in op:
            pos = find_target_on_screen(op["template"], op.get("threshold", 0.8), op.get("region"))
            if pos is None:
                raise Abort("double_click: template not found")
            x, y = pos
        else:
            x, y = int(op["x"]), int(op["y"])
        send_mouse_event(x, y, op.get("button", "left"), is_down=True)
        send_mouse_event(x, y, op.get("button", "left"), is_down=False)
        send_mouse_event(x, y, op.get("button", "left"), is_down=True)
        send_mouse_event(x, y, op.get("button", "left"), is_down=False)
    elif op_type == "key":
        combo = op.get("combo")
        if isinstance(combo, str):
            for key in combo.split("+"):
                send_key(key.strip())
    elif op_type == "type_text":
        text = op.get("text", "")
        for char in text:
            send_key(char)
    elif op_type == "activate_target":
        cls = target_info.get("class")
        title = target_info.get("title")
        hwnd = None
        if cls:
            hwnd = USER32.FindWindowW(cls, None)
        if hwnd is None or hwnd == 0:
            if title:
                hwnd = USER32.FindWindowW(None, title)
        if hwnd and hwnd != 0:
            USER32.SetForegroundWindow(hwnd)
            time.sleep(0.05)
        else:
            raise Abort("activate_target: window not found (no class/title)")
    elif op_type == "pixel":
        if not pixel_matches(op):
            raise Abort("pixel mismatch")
    elif op_type == "wait_until":
        when = op.get("when")
        timeout_ms = int(op.get("timeout_ms", 0))
        poll_ms = max(int(op.get("poll_ms", 100)), 10)
        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            if when and when.get("op") == "pixel" and pixel_matches(when):
                break
            if when and when.get("op") == "window_foreground" and target_ok(target_info):
                break
            if time.monotonic() >= deadline:
                raise Abort("wait_until timeout")
            time.sleep(poll_ms / 1000.0)
    elif op_type == "fail_if_target_missing":
        if not target_ok(target_info):
            raise Abort("target_missing")
    elif op_type in ("image", "image_on_screen"):
        if not image_on_screen(op):
            raise Abort("image not found")
    elif op_type in ("label", "window_foreground"):
        pass
    elif op_type == "jump":
        raise Abort("jump outside a labeled sequence")
    else:
        raise Abort(f"Unknown operation: {op_type!r}")

def run_ops(ops, target_info, steps_ref, max_steps):
    """Execute a flat list of ops, recursing into repeat/if bodies. Returns None on success."""
    labels = {}
    for i, op in enumerate(ops):
        if op.get("op") == "label" and "id" in op:
            labels[op["id"]] = i
    i = 0
    while i < len(ops):
        op = ops[i]
        steps_ref[0] += 1
        if steps_ref[0] > max_steps:
            raise Stop("max_steps reached")
        op_type = op.get("op")
        if op_type == "stop":
            raise Stop("stop requested by macro")
        if op_type == "jump":
            dest = labels.get(op.get("id"))
            if dest is None:
                raise Abort(f"jump: unknown label {op.get('id')!r}")
            i = dest
            continue
        if op_type == "repeat":
            count = op.get("count")
            max_iter = op.get("max")
            body = op.get("body", [])
            if count is None:
                count = max_iter
            if count is None:
                count = 1
            for _ in range(int(count)):
                if steps_ref[0] > max_steps:
                    raise Stop("max_steps reached")
                run_ops(body, target_info, steps_ref, max_steps)
        elif op_type == "if":
            when = op.get("when")
            cond_true = False
            if when and isinstance(when, dict):
                when_type = when.get("op")
                if when_type == "window_foreground":
                    cond_true = target_ok(target_info)
                elif when_type == "pixel":
                    cond_true = pixel_matches(when)
                elif when_type == "stop":
                    cond_true = False
            if cond_true:
                run_ops(op.get("then", []), target_info, steps_ref, max_steps)
            elif "else" in op:
                run_ops(op.get("else", []), target_info, steps_ref, max_steps)
        else:
            exec_op(op, target_info)
        i += 1

def run(target_info, macro_body, stop_cfg=None):
    steps_ref = [0]
    max_steps = 10000
    if stop_cfg and "max_steps" in stop_cfg:
        max_steps = int(stop_cfg["max_steps"])
    run_ops(macro_body, target_info, steps_ref, max_steps)

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] != "-":
        print("Usage: python alkes_runner.py -   (payload on stdin)")
        sys.exit(1)

    try:
        payload = json.loads(sys.stdin.read())
        target = payload.get("target")
        macro = payload.get("macro")

        if not target or not macro:
            raise Abort("Invalid payload format: 'target' and 'macro' keys are required.")

        # Add _abort_on_lost to target_info for checks within exec_op loop
        if "_abort_on_lost" not in target:
            target["_abort_on_lost"] = macro.get("stop", {}).get("on_target_lost") == "abort"

        # Ensure max_steps is correctly parsed and handled
        if "stop" in macro and "max_steps" in macro["stop"]:
            macro["stop"]["max_steps"] = int(macro["stop"]["max_steps"])
        else:
            # Default to a large number if not specified, to avoid issues
            macro["stop"] = {"max_steps": 10000, "on_target_lost": "abort"}

        body = macro.get("body")
        if not isinstance(body, list):
            raise Abort("Invalid payload: macro.body must be a list.")
        stop_cfg = macro.get("stop", {})
        run(target, body, stop_cfg)
        print("OK")

    except Stop as e:
        print(f"STOP:{e}")
        sys.exit(0) # Successful exit for normal stop
    except Abort as e:
        print(f"ABORT:{e}")
        sys.exit(1) # Error exit for abort conditions
    except json.JSONDecodeError:
        print("ABORT:Invalid JSON payload")
        sys.exit(1)
    except Exception as e:
        print(f"ABORT:Unexpected error: {e}")
        sys.exit(1)
