"""Windows sharing chooser. Runs in a short-lived child with its own Tk loop.

Only the local user can select the scope. No command-line grant, saved answer,
network listener or preference read from the working directory.
"""

import ctypes
import json
import sys
import time

DURATIONS = (5, 15, 30, 60, 120, 240, 480)
DEFAULT_MINUTES = 60
TIMEOUT = 90


def choose(request):
    import tkinter as tk
    from tkinter import ttk

    user = ctypes.WinDLL("user32")
    user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    zh = (ctypes.WinDLL("kernel32").GetUserDefaultUILanguage() & 0x3FF) == 4

    def tr(en, cn):
        return cn if zh else en

    title = "Freefall · Codex"
    root = tk.Tk()
    root.withdraw()
    root.title(title)
    root.resizable(False, False)
    root.attributes("-topmost", True)
    root.configure(bg="#ffffff")
    dpi = max(1.0, root.winfo_fpixels("1i") / 96)
    panel = tk.Frame(root, bg="white", padx=round(22 * dpi), pady=round(18 * dpi))
    panel.pack(fill="both", expand=True)
    font = "Microsoft YaHei UI" if zh else "Segoe UI"

    def label(text, size=10, bold=False, color="#243348"):
        w = tk.Label(
            panel,
            text=text,
            font=(font, size, "bold" if bold else "normal"),
            fg=color,
            bg="white",
            anchor="w",
            justify="left",
            wraplength=round(480 * dpi),
        )
        w.pack(anchor="w", pady=(0, round(8 * dpi)))
        return w

    target = request["display"]
    ids = ", ".join(str(i) for i in request["ids"])
    label(f"Freefall   /   Codex     ·     {tr('Display', '显示器')} {target}", 10, True, "#126a61")
    label(tr("Share this display with Codex?", "允许 Codex 查看这块屏幕吗？"), 16, True)
    label(
        tr(
            "Each request sends a full screenshot to this chat. Hide private information first. "
            "Mouse and keyboard input require another confirmation.",
            "每次请求都会将整屏截图发送到当前对话。请先隐藏敏感内容。鼠标和键盘操作需要另行确认。",
        )
    )
    duration = tk.StringVar(root, value=str(DEFAULT_MINUTES))
    row = tk.Frame(panel, bg="white")
    row.pack(fill="x", pady=(4, 10))
    tk.Label(row, text=tr("Sharing time in minutes", "共享时长（分钟）"), bg="white", font=(font, 10, "bold")).pack(
        side="left"
    )
    ttk.Combobox(row, state="readonly", textvariable=duration, values=DURATIONS, width=8).pack(side="right")
    all_screens = tk.BooleanVar(root, False)
    details = tk.BooleanVar(root, False)

    def check(text, var):
        tk.Checkbutton(
            panel,
            variable=var,
            text=text,
            bg="white",
            activebackground="white",
            font=(font, 10),
            anchor="w",
            wraplength=round(465 * dpi),
            justify="left",
        ).pack(fill="x")

    if len(request["ids"]) > 1:
        check(
            tr(f"Allow switching between displays {ids} during this session", f"本次允许在显示器 {ids} 之间切换"),
            all_screens,
        )
    check(
        tr("Include the foreground window title and visible control hints", "附带前台窗口标题和可见控件提示"), details
    )
    label(
        tr("Double-tap Esc to stop. Closing this window declines.", "连按两次 Esc 可结束共享。关闭本窗口视为拒绝。"),
        9,
        False,
        "#576579",
    )
    countdown = label("", 9, False, "#576579")
    result = {"answer": "declined"}

    def finish(answer):
        if answer == "allow" and time.monotonic() < deadline:
            result.update(answer="allow", minutes=int(duration.get()), all=all_screens.get(), details=details.get())
        elif answer == "timeout":
            result.update(answer="timeout")
        root.destroy()

    row = tk.Frame(panel, bg="white")
    row.pack(fill="x", pady=(6, 0))
    decline = ttk.Button(row, text=tr("Decline", "拒绝"), command=lambda: finish("declined"))
    decline.pack(side="left")
    ttk.Button(row, text=tr("Allow sharing", "允许共享"), command=lambda: finish("allow")).pack(side="right")
    root.protocol("WM_DELETE_WINDOW", lambda: finish("declined"))
    root.bind("<Escape>", lambda event: finish("declined"))
    root.update_idletasks()
    width, height = root.winfo_reqwidth(), root.winfo_reqheight()
    x, y, w, h = request["bounds"]
    # Tk uses negative positions as offsets from the right/bottom edge.
    # Move our own dialog in physical coordinates so left-hand screens work too.
    deadline = time.monotonic() + TIMEOUT
    user.GetAncestor.restype = ctypes.c_void_p
    root.deiconify()
    root.update_idletasks()
    hwnd = ctypes.c_void_p(user.GetAncestor(ctypes.c_void_p(root.winfo_id()), 2))
    user.SetWindowPos(hwnd, ctypes.c_void_p(-1), int(x + (w - width) / 2), int(y + (h - height) / 2), 0, 0, 0x41)
    root.lift()
    decline.focus_force()

    def tick():
        left = int(deadline - time.monotonic() + 0.999)
        if left <= 0:
            finish("timeout")
            return
        countdown.configure(text=tr(f"Automatically decline in {left}s", f"剩余 {left} 秒，超时将自动拒绝"))
        root.after(250, tick)

    tick()
    root.mainloop()
    return result


if __name__ == "__main__":
    print(json.dumps(choose(json.load(sys.stdin))))
