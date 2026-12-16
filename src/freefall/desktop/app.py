"""Freefall for Windows. Tk owns all windows. The planner runs on a worker."""

from __future__ import annotations

import asyncio
import queue
import re
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .. import __version__
from .._win32 import ensure_dpi_aware
from ..capture.displays import list_displays
from ..commands import Command, parse_line
from ..config import Config, DEFAULT_KEY_ENVS
from .session import MODELS, OFFLINE, Confirmation, Request, Session
from .voice import dictate

INK, MUTED, BORDER = "#191e26", "#586271", "#dce0e6"
LIGHT, WHITE, ORANGE, PALE = "#f4f6f9", "#ffffff", "#b93812", "#ffede4"
GREEN = "#007358"
FONT = "Microsoft YaHei UI"
EXAMPLES = ("向下滚动", "下一标签页", "输入 你好，Freefall！")
VISION_EXAMPLES = ("概括当前窗口的内容", "找到搜索框", "切换到下一个标签页")
OUTCOMES = {
    "done": "运行结束",
    "unverified": "结果待核对",
    "asked": "需要补充信息",
    "max_turns": "达到轮次上限",
    "timeout": "运行超时",
    "stopped": "已停止",
    "stuck": "无法继续",
    "error": "运行失败",
}
ACTIONS = {
    "move": "移动",
    "click": "点击",
    "double": "双击",
    "scroll": "滚动",
    "type": "输入",
    "press": "按键",
    "hold": "按住",
    "release": "松开",
    "drag": "拖动",
    "wait": "等待",
    "inspect": "查看",
    "say": "回复",
    "answer": "回复",
    "done": "计划结束",
}


def asset(name: str) -> Path:
    base = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[3]
    return base / "assets" / name


def describe(line: str) -> str:
    """Translate parsed coordinates and keys without altering the executable command."""
    cmd = parse_line(line)
    if not isinstance(cmd, Command):
        return line
    verb, args = cmd.verb, cmd.args
    label = ACTIONS.get(verb, verb)
    if verb == "scroll":
        dx, dy = args["dx"], args["dy"]
        parts = []
        if dy:
            parts.append(f"向{'下' if dy > 0 else '上'} {abs(dy)}")
        if dx:
            parts.append(f"向{'右' if dx > 0 else '左'} {abs(dx)}")
        return f"滚动   {'，'.join(parts)} 像素（截图坐标 {args['x']}, {args['y']}）"
    if verb == "press":
        names = {"control": "Ctrl", "cmd": "Win", "option": "Alt", "return": "Enter"}
        return "按键   " + " + ".join(names.get(k, k.upper()) for k in args["keys"])
    if verb in {"type", "answer", "say"}:
        return f"{label}   {args['text']}"
    return f"{label}   {line.partition(' ')[2]}"


def label(parent, text, size=10, color=INK, bold=False, **kw):
    return tk.Label(
        parent,
        text=text,
        bg=parent["bg"],
        fg=color,
        font=(FONT, size, "bold" if bold else "normal"),
        anchor="w",
        padx=0,
        pady=0,
        **kw,
    )


def button(parent, text, action, *, bg=LIGHT, fg=INK, size=10, pad=6):
    return tk.Button(
        parent,
        text=text,
        command=action,
        relief="flat",
        bd=0,
        highlightthickness=0,
        cursor="hand2",
        font=(FONT, size, "bold"),
        bg=bg,
        fg=fg,
        disabledforeground="#929ba7",
        activebackground="#e0e5eb" if bg in {LIGHT, WHITE, PALE} else "#333b48",
        activeforeground=fg,
        padx=12,
        pady=pad,
    )


class Desktop:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.scale = max(1, root.winfo_fpixels("1i") / 96)
        root.title(f"Freefall    ·    Windows   {__version__}")
        root.configure(bg=WHITE)
        root.minsize(self.px(780), self.px(510))
        root.geometry(f"{self.px(900)}x{self.px(570)}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.events = queue.SimpleQueue()
        self.running: Session | None = None
        self.recording = False
        self.finish, self.cancel = threading.Event(), threading.Event()
        self.closing = False
        self.prompt: tuple[tk.Toplevel, Confirmation] | None = None
        self.vars = {name: tk.StringVar(value=default) for name, (_, default) in MODELS.items()}
        self.keys = {name: tk.StringVar() for name in MODELS}
        self.live = tk.BooleanVar(value=False)
        self.displays = []
        self.vendor = "instant"
        self._layout()
        self.refresh()
        self.provider.current(list(MODELS).index(self.vendor))
        self._provider_changed()
        self.example(EXAMPLES[0])
        self.task.tag_add("sel", "1.0", "end-1c")
        self.task.focus_set()
        self.root.bind("<Control-Return>", lambda _: self.start())
        self.root.bind("<Escape>", lambda _: self.stop())
        self.root.bind("<Map>", self._restored)
        self.root.after(50, self._poll)

    def px(self, value):
        return round(value * self.scale)

    def _restored(self, event):
        if event.widget == self.root and self.running and self.running.request.vendor not in OFFLINE:
            self.stop()

    def _layout(self):
        p = self.px
        left = tk.Frame(self.root, bg=LIGHT, width=p(284))
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        panel = tk.Frame(left, bg=LIGHT)
        panel.pack(fill="both", expand=True, padx=p(22), pady=p(22))
        raw = tk.PhotoImage(file=str(asset("freefall-logo-light.png")))
        self.logo = raw.subsample(max(1, round(raw.width() / p(138))))
        tk.Label(panel, image=self.logo, bd=0, bg=LIGHT).pack(anchor="w")
        label(panel, "WINDOWS     /     " + __version__, 8, MUTED, True).pack(anchor="w", pady=(p(6), p(12)))
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "TCombobox",
            padding=p(6),
            bordercolor=BORDER,
            arrowcolor=MUTED,
            lightcolor=BORDER,
            darkcolor=BORDER,
            arrowsize=p(14),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", WHITE)],
            background=[("readonly", WHITE)],
            selectbackground=[("readonly", WHITE)],
            selectforeground=[("readonly", INK)],
        )
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 10))
        label(panel, "指令来源", bold=True).pack(anchor="w", pady=(p(5), p(6)))
        self.provider = ttk.Combobox(
            panel, values=[v[0] for v in MODELS.values()], font=(FONT, 10), state="readonly", width=12
        )
        self.provider.pack(fill="x")
        self.provider.bind("<<ComboboxSelected>>", self._provider_changed)
        self.details = tk.Frame(panel, bg=LIGHT)
        self.details.pack(fill="x", pady=(p(7), p(10)))
        display_row = tk.Frame(panel, bg=LIGHT)
        display_row.pack(fill="x")
        label(display_row, "显示器", bold=True).pack(side="left")
        self.reload = button(display_row, "刷新", self.refresh, fg=MUTED, size=9, pad=1)
        self.reload.pack(side="right")
        self.screen = ttk.Combobox(panel, font=(FONT, 10), state="readonly", width=12)
        self.screen.pack(fill="x", pady=(p(5), p(18)))
        label(panel, "操作模式", bold=True).pack(anchor="w")
        modes = tk.Frame(panel, bg=LIGHT)
        modes.pack(fill="x", pady=(p(7), p(8)))
        self.modes = []
        for i, name in enumerate(("仅预演", "实际执行")):
            b = button(modes, name, lambda n=i: self.mode(bool(n)), bg=WHITE)
            b.pack(side="left", expand=True, fill="x", padx=(0 if not i else p(4), 0))
            self.modes.append(b)
        self.hint = label(panel, "", 9, MUTED, wraplength=p(237), justify="left")
        self.hint.pack(fill="x")

        body = tk.Frame(self.root, bg=WHITE)
        body.pack(side="left", expand=True, fill="both", padx=p(28), pady=p(24))
        top = tk.Frame(body, bg=WHITE)
        top.pack(fill="x")
        label(top, "想让 Freefall 做什么？", 16, bold=True).pack(side="left")
        self.state = label(top, "就绪", 10, GREEN, True)
        self.state.pack(side="right")
        examples = tk.Frame(body, bg=WHITE)
        examples.pack(fill="x", pady=(p(16), p(11)))
        self.samples = []
        for _ in range(3):
            b = button(examples, "", None, bg=LIGHT, fg=MUTED, size=9, pad=p(4))
            b.pack(side="left", padx=(0, p(6)))
            self.samples.append(b)
        self.task = tk.Text(
            body,
            height=3,
            width=1,
            font=(FONT, 12),
            fg=INK,
            wrap="word",
            undo=True,
            relief="flat",
            highlightthickness=1,
            highlightcolor=ORANGE,
            highlightbackground=BORDER,
            padx=p(12),
            pady=p(12),
            spacing1=p(1),
        )
        self.task.pack(fill="x")
        self.task.bind("<Tab>", lambda event: event.widget.tk_focusNext().focus_set() or "break")
        line = tk.Frame(body, bg=WHITE)
        line.pack(fill="x", pady=(p(8), p(15)))
        self.mic = button(line, "语音输入", self.voice, size=9, pad=p(4))
        self.mic.pack(side="left")
        label(line, "  或按 Win + H 听写", 9, MUTED).pack(side="left")
        self.go = button(line, "开始预演", self.start, bg=INK, fg=WHITE, pad=p(7))
        self.go.pack(side="right")
        self.stop_button = button(line, "停止", self.stop, fg=ORANGE, bg=PALE, pad=p(7))
        tk.Frame(body, bg=BORDER, height=1).pack(fill="x")
        row = tk.Frame(body, bg=WHITE)
        row.pack(fill="x", pady=(p(14), p(7)))
        label(row, "本次记录", 11, bold=True).pack(side="left")
        self.clear = button(row, "清空", self.reset_log, bg=WHITE, fg=MUTED, size=9, pad=1)
        self.clear.pack(side="right")
        footer = tk.Frame(body, bg=WHITE)
        footer.pack(side="bottom", fill="x", pady=(p(12), 0))
        label(footer, "Ctrl + Enter  开始", 9, MUTED).pack(side="left")
        label(footer, "运行时连按两次 Esc 可停止", 9, MUTED).pack(side="right")
        trace = tk.Frame(body, bg=WHITE)
        trace.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(trace)
        self.log = tk.Text(
            trace,
            width=1,
            height=3,
            font=(FONT, 10),
            fg=INK,
            bg=WHITE,
            relief="flat",
            wrap="char",
            state="disabled",
            spacing3=p(6),
            yscrollcommand=scroll.set,
        )
        scroll.configure(command=self.log.yview)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", expand=True, fill="both")
        for tag, color in (("ok", GREEN), ("error", ORANGE), ("info", MUTED)):
            self.log.tag_configure(tag, foreground=color)
        self.reset_log()

    def _provider_changed(self, _event=None):
        self.provider.selection_clear()
        previous = self.vendor
        self.vendor = list(MODELS)[self.provider.current()]
        if previous != self.vendor:
            self.keys[previous].set("")
        vendor, p = self.vendor, self.px
        for child in self.details.winfo_children():
            child.destroy()
        self.fields = []
        if vendor in OFFLINE:
            hint = (
                "固定演示移动、点击和中文输入。任务内容不参与演示。"
                if vendor == "demo"
                else "一次处理一条快捷指令。支持滚动、按键与文字输入，无需联网或截屏。"
            )
            label(self.details, hint, 9, MUTED, wraplength=p(231), justify="left").pack(fill="x")
        else:
            title = "模型 ID（留空使用 Codex 默认值）" if vendor == "chatgpt" else "视觉模型 ID"
            entries = [(title, self.vars[vendor], "")]
            if vendor in DEFAULT_KEY_ENVS:
                title = "API 密钥（已配置环境变量）" if Config().api_key(vendor) else "API 密钥（仅本次打开期间）"
                entries.append((title, self.keys[vendor], "●"))
            for name, var, mask in entries:
                label(self.details, name, 9, MUTED).pack(fill="x", pady=(p(3), p(3)))
                field = tk.Entry(
                    self.details,
                    textvariable=var,
                    show=mask,
                    font=(FONT, 10),
                    relief="flat",
                    bg=WHITE,
                    fg=INK,
                    highlightthickness=1,
                    highlightbackground=BORDER,
                    highlightcolor=ORANGE,
                )
                field.pack(fill="x", ipady=p(4))
                self.fields.append(field)
        for b, text in zip(self.samples, EXAMPLES if vendor in OFFLINE else VISION_EXAMPLES):
            b.configure(text=text, command=lambda t=text: self.example(t))
        self.mode(False)
        self._controls(False)

    def example(self, text):
        self.task.delete("1.0", "end")
        self.task.insert("1.0", text)
        self.task.focus_set()

    def refresh(self):
        self.displays = list_displays()
        self.screen.configure(
            values=[
                f"{'主屏' if d.is_main else '副屏'} {d.display_id}   ·   {d.width_pt:.0f} × {d.height_pt:.0f}"
                for d in self.displays
            ]
        )
        if self.displays:
            self.screen.current(0)
        else:
            self.screen.set("未检测到显示器")

    def mode(self, live: bool):
        self.live.set(live)
        for i, b in enumerate(self.modes):
            selected = i == int(live)
            b.configure(bg=(ORANGE if live else INK) if selected else WHITE, fg=WHITE if selected else MUTED)
        info = "不发送鼠标和键盘事件。"
        if self.vendor not in OFFLINE:
            info = "预演也会将所选整屏交给模型。"
        if live:
            info = "控制真实鼠标和键盘。手动操作会停止任务。"
        self.hint.configure(text=info, fg=ORANGE if live else MUTED)
        self.go.configure(text="开始执行" if live else "开始预演", bg=ORANGE if live else INK)

    def write(self, text, tag=""):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def reset_log(self, empty=False):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        if not empty:
            self.write("运行后，这里会列出计划的动作和结果。", "info")
            self.write("选择 ChatGPT · Codex 可使用已登录的 Microsoft Store 版 Codex。", "info")

    def _controls(self, busy):
        state = "disabled" if busy else "normal"
        for w in [self.provider, self.screen]:
            w.configure(state="disabled" if busy else "readonly")
        for w in [self.reload, self.clear, *self.fields, *self.modes]:
            w.configure(state=state)
        if self.vendor == "demo":
            self.modes[1].configure(state="disabled")
        for w in [*self.samples, self.task, self.mic]:
            w.configure(state="disabled" if busy or self.vendor == "demo" else "normal")
        self.mic.configure(text="语音输入" if not self.recording else "完成录音")
        if self.recording:
            self.mic.configure(state="normal")
        if busy:
            self.go.pack_forget()
            self.stop_button.pack(side="right")
        else:
            self.stop_button.pack_forget()
            self.go.pack(side="right")

    def request(self):
        idx = self.screen.current()
        if idx < 0:
            raise ValueError("请刷新并选择显示器。")
        return Request(
            self.vendor,
            self.task.get("1.0", "end-1c").strip(),
            self.displays[idx],
            self.vars[self.vendor].get().strip(),
            self.keys[self.vendor].get().strip(),
            self.live.get(),
        )

    def start(self):
        if self.running or self.recording or self.closing:
            return "break"
        try:
            req = self.request()
            req.validate()
        except ValueError as exc:
            messagebox.showwarning("检查任务", str(exc), parent=self.root)
            return "break"
        consent = False
        if req.live or req.vendor not in OFFLINE:
            consent = messagebox.askyesno(
                "确认执行" if req.live else "确认共享屏幕",
                req.disclosure(),
                default="no",
                icon="warning",
                parent=self.root,
            )
            if not consent:
                return "break"
        self.reset_log(True)
        self.write(f"{MODELS[req.vendor][0]}   /   {'实际执行' if req.live else '仅预演'}", "info")
        self.state.configure(text="运行中", fg=ORANGE)
        self.running = session = Session(req, self.events.put)
        self._controls(True)
        if consent:
            self.root.iconify()

        def work():
            try:
                result = asyncio.run(session.run(consent=consent))
                status = OUTCOMES.get(result.status, result.status)
                if not req.live and result.status in {"done", "max_turns", "unverified"}:
                    status = "预演结束" if result.commands else "未生成动作"
                text = req.clean(result.error or result.summary or session.stop.reason or "")
                if not req.live:
                    text += "\n未操作鼠标和键盘。"
                self.events.put(("result", status, text.strip()))
            except Exception as exc:
                self.events.put(("result", "运行失败", req.clean(str(exc) or type(exc).__name__)[:640]))

        threading.Thread(target=work, name="desktop-session").start()
        return "break"

    def voice(self):
        if self.recording:
            self.finish.set()
            self.mic.configure(state="disabled")
            self.state.configure(text="转写中")
            return
        if self.running:
            return
        try:
            req = self.request()
        except ValueError as exc:
            messagebox.showwarning("检查任务", str(exc), parent=self.root)
            return
        key = (req.key or Config().api_key("openai") or "") if req.vendor == "openai" else ""
        target = "OpenAI（whisper-1，可能产生费用）" if key else "本机 Whisper 服务（127.0.0.1:8178，需提前启动）"
        if not messagebox.askyesno(
            "语音输入",
            f"录音最多 30 秒，音频将交给{target}。转写后可编辑任务，不会自动执行。\n\n开始录音吗？",
            default="no",
            parent=self.root,
        ):
            return
        self.recording = True
        self.finish.clear()
        self.cancel.clear()
        self._controls(True)
        self.state.configure(text="录音中", fg=ORANGE)

        def record():
            try:
                text = asyncio.run(dictate(self.finish, self.cancel, openai_key=key))
                self.events.put(("voice", "已转写", text))
            except Exception as exc:
                self.events.put(("voice", "转写失败", req.clean(str(exc))[:350] + "\n也可在任务框中按 Win + H 听写。"))

        threading.Thread(target=record, name="desktop-voice").start()

    def stop(self):
        if self.running:
            self.running.stop.trigger("用户停止")
        if self.recording:
            self.cancel.set()
        if self.running or self.recording:
            self.state.configure(text="停止中", fg=ORANGE)

    def close(self):
        self.closing = True
        self.stop()
        if not self.running and not self.recording:
            self.root.destroy()

    def _confirm(self, prompt: Confirmation):
        if prompt.ready.is_set() or not self.running or self.running.stop.stopped:
            prompt.ready.set()
            return
        box = tk.Toplevel(self.root, bg=WHITE)
        self.prompt = box, prompt
        box.title("Freefall · 请确认下一步")
        box.attributes("-topmost", True)
        label(box, "允许执行以下操作吗？", 13, bold=True).pack(padx=28, pady=16)
        text = tk.Text(box, width=42, height=6, wrap="char", bg=LIGHT, relief="flat", font=(FONT, 10))
        text.insert("end", prompt.text)
        text.configure(state="disabled")
        text.pack(padx=20)
        buttons = tk.Frame(box, bg=WHITE)
        buttons.pack(pady=18)

        def answer(yes=False):
            if self.prompt and self.prompt[1] is prompt:
                self.prompt = None
                box.destroy()
                prompt.answer = yes
                prompt.ready.set()

        box.protocol("WM_DELETE_WINDOW", answer)
        box.bind("<Escape>", lambda _: answer())
        no = button(buttons, "拒绝并停止", answer)
        no.pack(side="left", padx=6)
        button(buttons, "允许这一步", lambda: answer(True), bg=ORANGE, fg=WHITE).pack(side="left", padx=6)
        no.focus_force()

    def _line(self, line):
        if line.startswith("cmd "):
            _, n, cmd = line.split(maxsplit=2)
            if not cmd.startswith("done "):
                self.write(f"{n}    {describe(cmd)}")
        elif line.strip().startswith("gate: confirm"):
            self.write("此操作在执行时需要确认。", "error")
        elif re.search(r"DENIED|REFUSED|rejected:|SKIPPED|provider error:", line):
            self.write(line.strip(), "error")
        elif not line.startswith(("turn ", "  gate:", "say:", "answer:", "step_done ")):
            self.write(line.strip(), "info")

    def _poll(self):
        if self.prompt and self.prompt[1].ready.is_set():
            self.prompt[0].destroy()
            self.prompt = None
        while not self.events.empty():
            item = self.events.get_nowait()
            if isinstance(item, Confirmation):
                self._confirm(item)
            elif isinstance(item, str):
                self._line(item)
            else:
                kind, status, text = item
                self.running = None
                self.recording = False
                if self.closing:
                    self.root.destroy()
                    return
                self._controls(False)
                self.mode(False)
                if self.root.state() == "iconic":
                    self.root.deiconify()
                if kind == "voice":
                    if self.cancel.is_set():
                        status, text = "已取消", ""
                    elif status == "已转写":
                        self.example(text)
                        text = "请核对转写文本，再开始预演。"
                ok = status in {"已转写", "预演结束", "运行结束"}
                self.state.configure(text=status, fg=GREEN if ok else ORANGE)
                self.write(text or status, "ok" if ok else "error")
        self.root.after(50, self._poll)


def main():
    if sys.platform != "win32":
        raise SystemExit("Freefall Desktop requires Windows.")
    ensure_dpi_aware()
    root = tk.Tk()
    if getattr(sys, "frozen", False):
        root.iconbitmap(default=sys.executable)
    app = Desktop(root)
    if sys.argv[1:] in (["--self-test"], ["--check-codex"]):
        from .selftest import smoke

        try:
            code = smoke(app, check_codex=sys.argv[1] == "--check-codex")
        except Exception as exc:
            if sys.stderr is not None:
                print(type(exc).__name__, file=sys.stderr)
            code = 3
        raise SystemExit(code)
    root.mainloop()
