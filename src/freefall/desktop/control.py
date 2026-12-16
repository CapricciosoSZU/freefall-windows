"""Direct, opt-in Windows controller for a Codex stdio connection.

No planner, HTTP server or provider config. Only an explicit observation returns
pixels to the calling Codex client. A frame authorizes at most one short batch.
"""

from __future__ import annotations

import asyncio
import ctypes as ct
import json
import secrets
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from ..act.backend import make_input_backend
from ..act.interrupt import UserInputMonitor
from ..capture.displays import list_displays
from ..capture.gate import diff_score, encode_jpeg, thumbnail
from ..clock import SessionClock
from ..commands import Command, parse_line
from ..decide.local import LocalDecider
from ..safety import KillSwitch, SafetyGate
from ..types import DisplayGeometry, Frame
from . import windows
from .consent import DURATIONS, TIMEOUT
from .session import CheckedScreen, DesktopExecutor

FRAME_SECONDS = 60
MAX_EDGE = 1920
WINDOW_SWITCH_SECONDS = 2.0
FOCUS_SETTLE_SECONDS = 0.3
ALLOWED = {"move", "click", "double", "drag", "scroll", "press", "type", "wait"}


class UnstableFrame(RuntimeError):
    """Discard this frame and any remaining commands. A fresh observation is required."""


async def _choose(display, screens):
    # Run Tk on a main thread, outside the event loop and isolated from the project cwd.
    request = dict(
        display=display.display_id,
        ids=[d.display_id for d in screens],
        bounds=[display.x, display.y, display.width_pt, display.height_pt],
        offer_control=True,
    )
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-B",
        "-X",
        "utf8",
        str(Path(__file__).with_name("consent.py")),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        async with asyncio.timeout(TIMEOUT + 8):
            out, _ = await proc.communicate(json.dumps(request).encode())
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise RuntimeError("Sharing dialog failed. Check Python's Tcl/Tk installation.")
    decision = json.loads(out)
    if not isinstance(decision, dict):
        raise PermissionError("Invalid sharing response.")
    if decision.get("answer") == "timeout":
        raise PermissionError("共享弹窗已超时。请勿自动重试。")
    if (
        decision.get("answer") not in ("allow", "allow_control")
        or type(decision.get("minutes")) is not int
        or decision["minutes"] not in DURATIONS
        or type(decision.get("all", False)) is not bool
        or type(decision.get("details", False)) is not bool
    ):
        raise PermissionError("未获共享授权。请勿自动重试。")
    return decision


def _chinese() -> bool:
    return sys.platform == "win32" and ct.WinDLL("kernel32").GetUserDefaultUILanguage() & 0x3FF == 4


def _prompt(message: str) -> bool:
    """Topmost, default No. Timeout, a missing API or a closed dialog denies."""
    from ctypes import wintypes as wt

    dialog = ct.WinDLL("user32").MessageBoxTimeoutW
    dialog.argtypes = (wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT, wt.WORD, wt.DWORD)
    # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST
    result = dialog(None, message, "Freefall · Codex", 0x50134, 0, 55000)
    if result == 32000:
        raise PermissionError("键鼠授权弹窗已超时。请勿自动重试。")
    if not result:
        raise RuntimeError("Windows could not display the confirmation dialog.")
    return result == 6


def _display_info(d: DisplayGeometry) -> dict:
    return dict(display=d.display_id, primary=d.is_main, width=int(d.width_pt), height=int(d.height_pt))


def _commands(lines: list[str], frame: Frame) -> list[Command]:
    if not 1 <= len(lines) <= 8:
        raise ValueError("Use 1–8 Freefall commands per frame.")
    commands = []
    for line in lines:
        if not line.strip() or len(line) > 4100 or len(line.splitlines()) != 1 or "\n" in line or "\r" in line:
            raise ValueError("Expected one command per line.")
        cmd = parse_line(line, width=frame.width, height=frame.height)
        if not isinstance(cmd, Command) or cmd.verb not in ALLOWED:
            raise ValueError(f"Invalid or unsupported Freefall input at line {len(commands) + 1}.")
        commands.append(cmd)
    if sum(c.args["ms"] for c in commands if c.verb == "wait") > 2500:
        raise ValueError("Wait at most 2500 ms per batch.")
    return commands


def _grab(display):
    with CheckedScreen().grab(display, MAX_EDGE) as image:
        return image.width, image.height, encode_jpeg(image, 85), thumbnail(image)


def _current_thumbnail(display):
    with CheckedScreen().grab(display, MAX_EDGE) as image:
        return thumbnail(image)


@dataclass
class Snapshot:
    token: str
    frame: Frame
    thumb: object
    focus: tuple[int, int] | None
    activity: int


class Controller:
    def __init__(self):
        self._lock = asyncio.Lock()
        self._asking = threading.Event()
        self._executing = threading.Event()
        self._kill = KillSwitch()
        self._clock = SessionClock()
        self._snapshot: Snapshot | None = None
        self._display: DisplayGeometry | None = None
        self._scope: tuple[DisplayGeometry, ...] = ()
        self._details = False
        self._chooser = None
        self._monitor = None
        self._input_scope: tuple[DisplayGeometry, ...] = ()
        self._activity = 0
        self._deadline = 0.0
        self._timer: asyncio.TimerHandle | None = None
        self._executor = None

    async def displays(self) -> list[dict]:
        return [_display_info(d) for d in list_displays()]

    @property
    def _input_approved(self) -> bool:
        return self._display is not None and self._display in self._input_scope

    async def status(self) -> dict:
        """Report this connection's grants without opening a dialog or reading the desktop."""
        remaining = max(0, int(self._deadline - self._clock.now()))
        active = bool(remaining and self._monitor and not self._monitor.error and not self._kill.stopped)
        return dict(
            active=active,
            seconds_left=remaining if active else 0,
            displays=[s.display_id for s in self._scope] if active else [],
            input_approved=active and self._input_approved,
            input_displays=[s.display_id for s in self._input_scope] if active else [],
            window_hints=active and self._details,
            sharing_minutes=list(DURATIONS),
            commands=sorted(ALLOWED),
        )

    def _user_event(self, kind, keycode, at):
        # No key values are stored. User input invalidates a pending frame
        # and immediately interrupts posting, including inside a type line.
        if not self._asking.is_set():
            self._activity += 1
            if self._executing.is_set():
                self._kill.trigger("用户已接管。")

    def _revoke(self):
        if self._chooser:
            self._chooser.cancel()
            self._chooser = None
        if self._timer:
            self._timer.cancel()
            self._timer = None
        self._kill.trigger("Freefall 已停止。")
        self._deadline = 0
        self._snapshot = self._display = None
        self._scope = ()
        self._details = False
        self._input_scope = ()
        if self._executor:
            self._executor.release_all()
        if self._monitor:
            self._monitor.stop()
            self._monitor = None

    async def stop(self) -> dict:
        # No lock: the stop must also interrupt a pending dialog or batch.
        self._revoke()
        return {"stopped": True}

    async def close(self) -> None:
        self._revoke()

    def _check(self):
        if self._kill.stopped or self._clock.now() >= self._deadline or not self._monitor or self._monitor.error:
            raise RuntimeError(self._kill.reason or "Freefall session ended. Do not retry without the user.")

    async def _ask(self, message: str) -> None:
        self._asking.set()
        try:
            allowed = await asyncio.to_thread(_prompt, message)
            if not allowed or self._kill.stopped:
                raise PermissionError("未获授权或已停止。请勿自动重试。")
            await asyncio.sleep(FOCUS_SETTLE_SECONDS)
        finally:
            self._asking.clear()

    async def _begin(self, display: DisplayGeometry, screens):
        self._revoke()
        self._kill = KillSwitch()
        self._chooser = asyncio.create_task(_choose(display, screens))
        try:
            grant = await self._chooser
        finally:
            self._chooser = None
        if self._kill.stopped or list_displays() != screens:
            raise RuntimeError("Sharing stopped or the display layout changed.")
        self._scope = tuple(screens) if grant.get("all") is True else (display,)
        # Only the explicit local control button covers every selected display.
        # A later input prompt with a command preview covers just the current display.
        self._input_scope = self._scope if grant.get("answer") == "allow_control" else ()
        self._details = grant.get("details") is True
        duration = grant["minutes"] * 60
        self._deadline = self._clock.now() + duration
        loop = asyncio.get_running_loop()
        active = self._kill

        def end_lease():
            if self._kill is active:
                self._revoke()

        self._timer = loop.call_later(duration, end_lease)
        self._monitor = UserInputMonitor(
            active, on_user_input=self._user_event, on_kill=lambda: loop.call_soon_threadsafe(end_lease)
        ).start()
        self._check()
        self._display = display
        await asyncio.sleep(WINDOW_SWITCH_SECONDS)

    async def observe(self, display: int = 0) -> tuple[dict, bytes]:
        if self._lock.locked():
            raise RuntimeError("Freefall is busy.")
        async with self._lock:
            self._snapshot = None
            screens = list_displays()
            chosen = next((d for d in screens if (d.is_main if display == 0 else d.display_id == display)), None)
            if chosen is None:
                raise ValueError("Display unavailable. Call freefall_displays.")
            try:
                if chosen not in self._scope or self._clock.now() >= self._deadline:
                    await self._begin(chosen, screens)
                if self._display != chosen:
                    self._display = chosen
                    if chosen not in self._input_scope:
                        self._input_scope = ()
                self._check()
                if chosen not in list_displays():
                    raise RuntimeError("Display changed before capture.")
                focus, activity = windows.foreground(), self._activity
                width, height, jpeg, thumb = await asyncio.to_thread(_grab, chosen)
                hints = {}
                if self._details and focus and windows.on_display(focus[0], chosen):
                    hints = await asyncio.to_thread(windows.hints, focus, chosen, width, height)
                self._check()
                if chosen not in list_displays():
                    raise RuntimeError("Display layout changed.")
                if activity != self._activity or focus != windows.foreground():
                    raise UnstableFrame("画面已丢弃。前台变化或用户正在操作，请等用户完成后重新观察。")
                frame = Frame(jpeg, width, height, self._clock.now(), display=chosen)
                token = secrets.token_hex(12)
                self._snapshot = Snapshot(token, frame, thumb, focus, activity)
                return {
                    "frame_id": token,
                    "display": chosen.display_id,
                    "width": width,
                    "height": height,
                    "coordinates": "JPEG pixels",
                    "keyboard_on_display": bool(focus and windows.on_display(focus[0], chosen)),
                    "session": await self.status(),
                    **hints,
                    "valid_seconds": max(0, min(FRAME_SECONDS, int(self._deadline - frame.t))),
                }, jpeg
            except UnstableFrame:
                raise
            except BaseException:
                self._revoke()
                raise

    def _fresh(self, snap: Snapshot) -> None:
        self._check()
        if self._display not in list_displays() or self._activity != snap.activity or windows.modifiers_down():
            raise RuntimeError("Display or user input changed. Observe again before acting.")
        if not snap.focus or windows.foreground() != snap.focus or self._clock.now() - snap.frame.t >= FRAME_SECONDS:
            raise UnstableFrame("Frame is stale or focus changed. Observe again before acting.")

    async def _authorize(self, snap: Snapshot, commands: list[Command], intent: str):
        gate = SafetyGate(LocalDecider(), live=True, platform="windows", confirmations=True)
        # Assess the whole batch before the first post. A denied later command
        # must not leave partial input behind. No persistent holds are allowed.
        verdicts = []
        for command in commands:
            verdict = await gate.assess(command, snap.frame, context=intent)
            if verdict.action == "deny":
                raise PermissionError(f"Freefall refused input: {verdict.reason}")
            verdicts.append(verdict)
        reasons = [v.reason for v in verdicts if v.action == "confirm"]
        if not self._input_approved or reasons:
            remaining = int(self._deadline - self._clock.now())
            display = self._display.display_id
            if _chinese():
                intro = (
                    "此操作需要再次确认。"
                    if self._input_approved
                    else (
                        f"允许 Codex 在本次共享期间操作显示器 {display} 的前台鼠标和键盘吗？"
                        f"\n剩余共享时间约 {remaining} 秒。切换屏幕将再次询问。"
                    )
                )
                purpose, commands_label = "意图（由模型描述）", "本次指令"
                reminder = "请确认前台窗口正确。手动操作可中断，连按两次 Esc 停止。"
            else:
                intro = (
                    "Confirm this action?"
                    if self._input_approved
                    else (
                        f"Allow Codex to control the mouse and keyboard on display {display} for this session?"
                        f"\nAbout {remaining} seconds left. Switching displays prompts again."
                    )
                )
                purpose, commands_label = "Intent (from the model)", "Commands"
                reminder = "Check the foreground window. Intervene to interrupt or press Esc twice to stop."
            # Show the full commands for review. Do not cut a long command in half.
            details = "\n".join(c.raw for c in commands)
            if len(details) > 1000:
                raise ValueError("Batch too long to review. Split it into shorter steps.")
            await self._ask(
                f"{intro}\n\n{purpose}\n{intent}\n\n{commands_label}\n{details}\n"
                + "\n".join(dict.fromkeys(reasons))
                + "\n\n"
                + reminder
            )
            self._fresh(snap)
            if not self._input_approved:
                self._input_scope = (self._display,)

        async def confirmed(cmd, verdict):
            # Approval only covers the exact pre-assessed commands above.
            return bool(reasons) and self._input_approved and verdict.reason in reasons

        gate.confirm = confirmed
        for command, verdict in zip(commands, verdicts):
            if (await gate.finalize(command, verdict)).action != "allow":
                raise PermissionError("Action not approved.")

    async def act(self, frame_id: str, lines: list[str], intent: str) -> dict:
        if self._lock.locked():
            raise RuntimeError("Freefall is busy.")
        async with self._lock:
            snap = self._snapshot
            if snap is None or frame_id != snap.token:
                raise ValueError("Unknown or consumed frame_id. Observe again.")
            self._snapshot = None
            commands = _commands(lines, snap.frame)
            if not intent.strip() or len(intent) > 240 or not intent.isprintable():
                raise ValueError("Describe the target and intended result in 1–240 printable characters.")
            self._fresh(snap)
            if any(c.verb in {"type", "press"} for c in commands) and not windows.on_display(
                snap.focus[0], self._display
            ):
                raise RuntimeError("Keyboard target is on another display. Focus the visible target and observe again.")
            completed = 0
            try:
                await self._authorize(snap, commands, intent)
                self._fresh(snap)
                current = await asyncio.to_thread(_current_thumbnail, self._display)
                if diff_score(snap.thumb, current) > 3:
                    raise UnstableFrame("Screen changed. Observe again.")
                self._executing.set()
                self._fresh(snap)
                executor = DesktopExecutor(make_input_backend(True), self._clock, self._kill, live=True)
                self._executor = executor
                for cmd in commands:
                    self._check()
                    if windows.modifiers_down():
                        raise RuntimeError("Modifier state changed. Observe again.")
                    if windows.foreground() != snap.focus:
                        raise UnstableFrame(f"{completed} complete commands. Foreground changed. Observe again.")
                    result = await executor.execute(cmd, snap.frame)
                    if result.error or not result.injected:
                        raise RuntimeError(result.error or "Windows did not accept input.")
                    completed += 1
                self._check()
                return {"completed": completed, "verified": False, "next": "Observe to verify the result."}
            except UnstableFrame:
                # A changing window consumes the frame, not the user's display grant.
                # Never retain an action-specific confirmation or replay the batch.
                if self._kill.stopped or self._activity != snap.activity:
                    self._revoke()
                raise
            except asyncio.CancelledError:
                self._revoke()
                raise
            except Exception as exc:
                self._revoke()
                raise RuntimeError(f"{completed} complete commands before stop. {exc}") from exc
            finally:
                if self._executor:
                    self._executor.release_all()
                    self._executor = None
                self._executing.clear()
