"""Small Win32 checks used only in Windows sessions."""

import ctypes as ct
import os
from ctypes import wintypes as wt


def foreground() -> tuple[int, int] | None:
    user = ct.WinDLL("user32")
    user.GetForegroundWindow.restype = wt.HWND
    user.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
    hwnd = user.GetForegroundWindow()
    pid = wt.DWORD()
    if not hwnd or not user.GetWindowThreadProcessId(hwnd, ct.byref(pid)) or pid.value == os.getpid():
        return None
    return hwnd, pid.value


def modifiers_down() -> bool:
    pressed = ct.WinDLL("user32").GetAsyncKeyState
    return any(pressed(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C))


def on_display(hwnd, display) -> bool:
    """Keys go to the focused window. Require its center on the observed screen."""
    rect = wt.RECT()
    if not ct.WinDLL("user32").GetWindowRect(wt.HWND(hwnd), ct.byref(rect)):
        return False
    x, y = (rect.left + rect.right) / 2, (rect.top + rect.bottom) / 2
    return display.x <= x < display.x + display.width_pt and display.y <= y < display.y + display.height_pt


def _bounds(rect, display, width, height):
    left, top, right, bottom = rect
    xscale, yscale = width / display.width_pt, height / display.height_pt
    x0 = max(0, round((left - display.x) * xscale))
    y0 = max(0, round((top - display.y) * yscale))
    x1 = min(width, round((right - display.x) * xscale))
    y1 = min(height, round((bottom - display.y) * yscale))
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1 - x0, y1 - y0]


def hints(focus, display, width, height):
    """Bound visible native controls. Never read child text, values, or background titles."""
    import win32gui as gui

    hwnd, _ = focus
    if foreground() != focus or not on_display(hwnd, display):
        return {}
    controls = []

    def child(handle, unused):
        if len(controls) >= 64 or not gui.IsWindowVisible(handle):
            return
        role = gui.GetClassName(handle)
        if role.casefold() not in {
            "button",
            "edit",
            "combobox",
            "systreeview32",
            "syslistview32",
            "systabcontrol32",
            "listbox",
            "scrollbar",
            "toolbarwindow32",
        }:
            return
        rect = gui.GetWindowRect(handle)
        x, y = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
        if not (display.x <= x < display.x + display.width_pt and display.y <= y < display.y + display.height_pt):
            return
        if gui.WindowFromPoint((x, y)) != handle:
            return
        bounds = _bounds(rect, display, width, height)
        if bounds:
            controls.append(dict(role=role, xywh=bounds, enabled=bool(gui.IsWindowEnabled(handle))))

    try:
        rect = _bounds(gui.GetWindowRect(hwnd), display, width, height)
        if not rect:
            return {}
        gui.EnumChildWindows(hwnd, child, None)
        title = gui.GetWindowText(hwnd)[:180]
        if foreground() == focus and on_display(hwnd, display):
            return {"foreground": dict(title=title, xywh=rect, controls=controls)}
    except gui.error:
        pass
    return {}
