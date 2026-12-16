"""One user-approved Windows run. No daemon, saved keys, screenshots or task history."""

from __future__ import annotations

import asyncio
import re
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Callable

from .. import instant
from ..act.backend import make_input_backend
from ..act.executor import ExecResult, Executor
from ..act.interrupt import UserInputMonitor
from ..brain import Brain, BrainConfig, RunResult
from ..capture.backends import make_backend
from ..capture.capturer import Capturer
from ..capture.displays import cursor_position, list_displays
from ..capture.ring import FrameRing
from ..clock import SessionClock
from ..config import Config, DEFAULT_BASE_URLS, DEFAULT_KEY_ENVS
from ..decide.local import LocalDecider
from ..providers import chatgpt, get_provider
from ..providers._http import aclose_all
from ..providers.fake import FakeProvider
from ..redact import redact
from ..safety import KillSwitch, SafetyGate
from ..tasks import TaskStore
from ..types import DisplayGeometry, Frame

# Each provider has a separate field in the UI. A key pasted for one service
# must never follow a selection change to another endpoint.
MODELS = {
    "demo": ("离线演示", ""),
    "instant": ("离线快捷指令", ""),
    "chatgpt": ("ChatGPT · Codex", ""),
    "ollama": ("Ollama", "qwen3-vl:8b"),
    "lmstudio": ("LM Studio", ""),
    "openai": ("OpenAI", "gpt-4.1-mini"),
    "gemini": ("Google Gemini", "gemini-3.1-flash-lite"),
    "anthropic": ("Anthropic", "claude-haiku-5-5"),
    "openrouter": ("OpenRouter", "google/gemini-3.1-flash-lite"),
}
OFFLINE = {"demo", "instant"}
SWITCH_SECONDS = 3
SHORTCUTS = {
    "向下滚动": "scroll down",
    "向上滚动": "scroll up",
    "下一标签页": "next tab",
    "上一标签页": "previous tab",
    "放大": "zoom in",
    "缩小": "zoom out",
    "撤销": "undo",
    "全选": "press ctrl+a",
    "复制": "press ctrl+c",
    "粘贴": "press ctrl+v",
}


def shortcut(text: str) -> str:
    """Use the shared instant grammar for one command only. No model fallback."""
    text = text.strip()
    if text.startswith("输入 ") and text[3:].strip() and len(text) <= 500 and not re.search(r"[\x00-\x1f]", text):
        intent = instant.Intent("type", text=text[3:])
    else:
        intent = instant.match(SHORTCUTS.get(text, text), platform="windows")
    if intent is None or intent.kind not in {"scroll", "press", "type"}:
        raise ValueError("请尝试“向下滚动”、“下一标签页”、“输入 你好”或 press ctrl+l。复杂任务请切换到视觉模型。")
    return instant.plan(intent, 1280, 720)[0]


@dataclass(frozen=True)
class Request:
    vendor: str
    task: str
    display: DisplayGeometry
    model: str = ""
    key: str = field(default="", repr=False)
    live: bool = False

    def validate(self) -> None:
        if self.vendor not in MODELS or (self.vendor == "demo" and self.live):
            raise ValueError("离线演示只允许预演。")
        if self.vendor != "demo" and not self.task.strip():
            raise ValueError("请先输入任务。")
        if self.vendor == "instant":
            shortcut(self.task)
        if self.vendor not in OFFLINE | {"chatgpt"} and not self.model.strip():
            raise ValueError("请填写支持图像输入的模型名称。")
        if self.vendor in DEFAULT_KEY_ENVS and not self.key and not Config().api_key(self.vendor):
            raise ValueError(f"请输入 API 密钥，或设置 {DEFAULT_KEY_ENVS[self.vendor][0]}。")

    def clean(self, text: str) -> str:
        return redact(text.replace(self.key, "[redacted]") if self.key else text)

    def disclosure(self) -> str:
        screen = f"显示器 {self.display.display_id}（{self.display.width_pt:.0f} × {self.display.height_pt:.0f}）"
        if self.vendor == "instant":
            info = f"离线执行一条指令\n{shortcut(self.task)}\n不截图，不联网。滚动位置为{screen}中心。"
        else:
            dest = "ChatGPT（通过本机 Codex）" if self.vendor == "chatgpt" else DEFAULT_BASE_URLS[self.vendor]
            info = f"将把任务和{screen}的整屏截图交给\n{dest}\n请先隐藏敏感内容。模型服务可能产生费用。"
        if self.live:
            return (
                info
                + "\n\n允许本次控制鼠标和键盘？键盘作用于前台窗口。请在 3 秒内切到目标窗口，之后移动鼠标或按键即停止。"
            )
        return info + "\n\n仅预演，不操作鼠标和键盘。窗口最小化后有 3 秒切换到目标窗口。继续吗？"


class DesktopConfig(Config):
    """The consent dialog names fixed destinations. Ignore CLI URL overrides."""

    def __init__(self, request: Request):
        super().__init__(provider=f"{request.vendor}:{request.model}", decider="local")
        self._request = request

    def base_url_unchecked(self, vendor: str) -> str:
        return self.base_urls.get(vendor, "").rstrip("/")

    def api_key(self, vendor: str) -> str | None:
        if vendor == self._request.vendor:
            return self._request.key or super().api_key(vendor)
        return None


@dataclass
class Confirmation:
    text: str
    answer: bool = False
    ready: threading.Event = field(default_factory=threading.Event)


def _provider(req: Request, workdir: str):
    if req.vendor == "demo":
        script = 'move 640 360\nclick 640 360\ntype "你好，Freefall！"\ndone "已模拟移动、点击和中文输入。"\n'
        return FakeProvider(script=script, chunk=8, delay_s=0.06)
    if req.vendor == "instant":
        return FakeProvider(script=shortcut(req.task) + '\ndone "快捷指令已处理。"\n')
    cfg = DesktopConfig(req)
    cfg.data_dir = workdir
    return get_provider(cfg.provider, cfg)


class CheckedScreen:
    """Do not silently switch to a different display after consent."""

    def __init__(self):
        self.backend = make_backend("mss")
        self.name = self.backend.name

    def grab(self, display: DisplayGeometry, max_edge: int):
        if display not in list_displays():
            raise RuntimeError("显示器布局已改变，请重新选择。")
        return self.backend.grab(display, max_edge)


class DesktopExecutor(Executor):
    """Reject a stale display or our own foreground window before posting a line."""

    async def execute(self, cmd, frame):
        if self.live:
            from .windows import foreground

            if not frame or frame.display not in list_displays() or not foreground():
                self.killswitch.trigger("目标窗口或显示器不可用，已停止。")
                return ExecResult(cmd, error=self.killswitch.reason)
        return await super().execute(cmd, frame)


class Session:
    def __init__(self, request: Request, notify: Callable[[str | Confirmation], None]):
        self.request = request
        self.notify = notify
        self.stop = KillSwitch()
        self.asking = threading.Event()
        self.armed = threading.Event()

    def _intervene(self, kind, keycode, at):
        # A real input always wins. The two-Esc stop remains active even
        # during a confirmation, independently of this callback.
        if self.armed.is_set() and not self.asking.is_set():
            self.stop.trigger("检测到手动操作，已停止。")

    async def _confirm(self, cmd, verdict) -> bool:
        from .windows import foreground, modifiers_down

        if modifiers_down() or self.stop.stopped:
            return False
        target = foreground()
        if not target:
            return False
        prompt = Confirmation(self.request.clean(f"{cmd.raw}\n\n{verdict.reason}"))
        self.asking.set()
        try:
            self.notify(prompt)
            async with asyncio.timeout(60):
                while not prompt.ready.is_set() and not self.stop.stopped:
                    await asyncio.sleep(0.05)
            if not prompt.answer or self.stop.stopped:
                return False
            # The dialog must give the original window back its focus.
            await asyncio.sleep(0.2)
            return foreground() == target and not modifiers_down() and not self.stop.stopped
        finally:
            self.asking.clear()
            prompt.ready.set()

    async def run(self, *, consent: bool = False) -> RunResult:
        req = self.request
        req.validate()
        if (req.live or req.vendor not in OFFLINE) and not consent:
            raise PermissionError("需要先确认本次共享范围和操作模式。")
        if self.stop.stopped:
            return RunResult("stopped", self.stop.reason or "")
        with tempfile.TemporaryDirectory(prefix="freefall-") as workdir:
            task = asyncio.create_task(self._plan(workdir))
            try:
                async with asyncio.timeout(150):
                    while not task.done() and not self.stop.stopped:
                        await asyncio.wait({task}, timeout=0.05)
                    if task.done():
                        return task.result()
                    return RunResult("stopped", self.stop.reason or "")
            except TimeoutError:
                self.stop.trigger("超时")
                return RunResult("timeout", "任务超时。")
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                await aclose_all()
                await chatgpt.close_all()

    async def _plan(self, workdir: str) -> RunResult:
        req = self.request
        provider = _provider(req, workdir)
        clock, ring = SessionClock(), FrameRing()
        offline = req.vendor in OFFLINE
        monitor = capturer = executor = None
        tasks = TaskStore()
        try:
            if req.live or not offline:
                if req.display not in list_displays():
                    raise RuntimeError("显示器布局已改变，请重新选择。")
                monitor = UserInputMonitor(self.stop, on_user_input=self._intervene if req.live else None).start()
                if monitor.error:
                    raise RuntimeError(f"无法开启紧急停止，任务已取消。{monitor.error}")
                await asyncio.sleep(SWITCH_SECONDS)
                self.armed.set()
            if req.vendor == "chatgpt":
                self.notify("正在检查 Codex 登录与工具权限…")
                await provider.warm()
            if req.live or not offline:
                if req.display not in list_displays():
                    raise RuntimeError("显示器布局已改变，请重新选择。")
            if req.live:
                from .windows import foreground, modifiers_down

                if modifiers_down() or not foreground():
                    raise RuntimeError("请先松开修饰键，并将目标窗口切到前台。")
            if self.stop.stopped:
                return RunResult("stopped", self.stop.reason or "")
            executor = DesktopExecutor(make_input_backend(req.live), clock, self.stop, live=req.live)
            if offline:
                # No screenshot is created. A geometry-only frame maps a scroll
                # to the center of the chosen display in physical pixels.
                ring.push(Frame(jpeg=b"", width=1280, height=720, t=clock.now(), display=req.display))
            else:
                capturer = Capturer(
                    CheckedScreen(),
                    req.display,
                    clock,
                    ring,
                    on_capture_lost=lambda: self.stop.trigger("屏幕捕获中断，已停止。"),
                ).start()
                if await ring.wait_first() is None:
                    raise RuntimeError(capturer.last_error or "无法读取显示器。")
            decider = LocalDecider()
            gate = SafetyGate(decider, live=req.live, confirm=self._confirm, platform="windows")
            brain = Brain(
                provider=provider,
                decider=decider,
                ring=ring,
                executor=executor,
                tasks=tasks,
                gate=gate,
                clock=clock,
                killswitch=self.stop,
                cursor=None if offline else cursor_position,
                printer=lambda line: self.notify(req.clean(line)),
                config=BrainConfig(
                    platform="windows",
                    language="zh",
                    dry_run=not req.live,
                    show_events=False,
                    app_response_timeout_s=0 if offline else 1.5,
                    max_turns=1 if offline or not req.live else 10,
                    verify_done=req.live and not offline,
                    early_done_threshold=None,
                ),
            )
            return await brain.run("离线演示" if req.vendor == "demo" else req.task)
        finally:
            if executor:
                executor.release_all()
            if capturer:
                capturer.stop()
            if monitor:
                monitor.stop()
            tasks.close()
