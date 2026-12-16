"""Windows drive checks with no real display, dialog, input event or network."""

import asyncio
from types import SimpleNamespace

import pytest
from PIL import Image

from brain_host import as_brain_host
from freefall.act.quartz import DryRunBackend
from freefall.desktop import control
from freefall.types import DisplayGeometry


@pytest.fixture
def env(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    display = DisplayGeometry(7, -1920, 0, 1920, 1080, 1.0, True)
    env = SimpleNamespace(
        focus=(2, 3),
        accept=True,
        screen=display,
        sink=DryRunBackend(),
        prompts=[],
        grabs=[],
        on_target=True,
        color="white",
        released=False,
        error=None,
    )
    env.ctl = control.Controller()
    monkeypatch.setattr(control, "list_displays", lambda: [env.screen])
    monkeypatch.setattr("freefall.desktop.session.list_displays", lambda: [env.screen])
    monkeypatch.setattr(control, "make_input_backend", lambda live: env.sink if live else pytest.fail("dry run"))
    monkeypatch.setattr(control.windows, "foreground", lambda: env.focus)
    monkeypatch.setattr(control.windows, "modifiers_down", lambda: False)
    monkeypatch.setattr(control.windows, "on_display", lambda hwnd, screen: env.on_target)
    monkeypatch.setattr(control, "FOCUS_SETTLE_SECONDS", 0)
    monkeypatch.setattr(control, "WINDOW_SWITCH_SECONDS", 0)

    class Monitor:
        def __init__(self, kill, on_user_input, on_kill):
            env.key = on_user_input
            env.esc = on_kill
            self.error = env.error

        def start(self):
            return self

        def stop(self):
            env.released = True

    class Screen:
        def grab(self, d, edge):
            assert d == env.screen
            env.grabs.append(d)
            return Image.new("RGB", (640, 360), env.color)

    def prompt(text):
        env.prompts.append(text)
        return env.accept

    monkeypatch.setattr(control, "UserInputMonitor", Monitor)

    async def choose(display, screens):
        if not prompt(str(display.display_id)):
            raise PermissionError("sharing declined")
        return dict(
            answer=getattr(env, "answer", "allow"),
            minutes=60,
            all=getattr(env, "all", False),
            details=getattr(env, "details", False),
        )

    monkeypatch.setattr(control, "_choose", choose)
    monkeypatch.setattr(control, "_prompt", prompt)
    monkeypatch.setattr(control, "CheckedScreen", Screen)
    return env


def test_observe_act_verify_stop(env):
    async def go():
        c = env.ctl
        assert (await c.displays())[0]["display"] == 7
        assert env.grabs == env.prompts == []
        meta, jpeg = await c.observe()
        assert jpeg.startswith(b"\xff\xd8") and meta["width"] == 640 and meta["display"] == 7
        cmds = ["click 10 20", 'type "中文"']
        result = await c.act(meta["frame_id"], cmds, "Click in the visible text editor")
        assert result == {"completed": 2, "verified": False, "next": "Observe to verify the result."}
        assert env.sink.posted[0].x < 0 and env.sink.posted[-1].text == "中文"
        assert len(env.prompts) == 2
        with pytest.raises(ValueError, match="consumed"):
            await c.act(meta["frame_id"], cmds, "again")
        second, _ = await c.observe(7)
        assert second["frame_id"] != meta["frame_id"] and len(env.prompts) == 2
        await c.stop()
        assert env.released and c._snapshot is None
        with pytest.raises(ValueError):
            await c.act(second["frame_id"], cmds, "again")

    asyncio.run(go())


def test_joint_consent_one_prompt_until_stop(env):
    async def go():
        c = env.ctl
        env.answer = "allow_control"
        for line in ["move 2 3", "click 4 5", 'type "sample"', "scroll 10 10 0 100"]:
            info, _ = await c.observe()
            assert info["session"]["input_displays"] == [7]
            assert info["session"]["input_approved"]
            assert (await c.act(info["frame_id"], [line], "edit test document"))["completed"] == 1
        assert len(env.prompts) == 1
        # A space can activate a button if the target field is unknown.
        info, _ = await c.observe()
        await c.act(info["frame_id"], ['type "sample text"'], "edit test document")
        assert len(env.prompts) == 2 and "the focused element is unknown" in env.prompts[-1]
        await c.stop()
        assert (await c.status())["input_displays"] == []
        env.answer = "allow"
        info, _ = await c.observe()
        assert not info["session"]["input_approved"]
        await c.act(info["frame_id"], ["move 10 10"], "point at a field")
        assert len(env.prompts) == 4
        await c.stop()

    asyncio.run(go())


def test_joint_consent_respects_display_selection(env, monkeypatch):
    first = env.screen
    second = DisplayGeometry(8, 0, 0, 1920, 1080, 1.0, False)
    screens = [first, second]
    monkeypatch.setattr(control, "list_displays", lambda: screens)
    monkeypatch.setattr("freefall.desktop.session.list_displays", lambda: screens)

    async def go():
        c = env.ctl
        env.answer = "allow_control"
        env.all = True
        for display in (first, second, first):
            env.screen = display
            info, _ = await c.observe(display.display_id)
            assert info["session"]["input_displays"] == [7, 8]
            await c.act(info["frame_id"], ["move 10 10"], "move pointer")
        assert len(env.prompts) == 1
        await c.stop()
        env.all = False
        info, _ = await c.observe(7)
        assert info["session"]["input_displays"] == [7]
        before_decline = list(env.grabs)
        env.accept = False
        with pytest.raises(PermissionError):
            await c.observe(8)
        assert len(env.prompts) == 3 and not (await c.status())["active"]
        assert env.grabs == before_decline

    asyncio.run(go())


def test_joint_consent_never_reuses_a_risky_confirmation(env):
    async def go():
        c = env.ctl
        env.answer = "allow_control"
        info, _ = await c.observe()
        env.color = "black"
        with pytest.raises(control.UnstableFrame):
            await c.act(info["frame_id"], ["press ctrl+w"], "close test tab")
        assert len(env.prompts) == 2 and "ctrl+w" in env.prompts[-1]
        assert not env.sink.posted and (await c.status())["input_approved"]
        with pytest.raises(ValueError, match="consumed"):
            await c.act(info["frame_id"], ["press ctrl+w"], "close test tab")
        info, _ = await c.observe()
        env.accept = False
        with pytest.raises(RuntimeError):
            await c.act(info["frame_id"], ["press ctrl+w"], "close test tab")
        assert len(env.prompts) == 3 and "ctrl+w" in env.prompts[-1]
        assert not env.sink.posted and not (await c.status())["active"]

    asyncio.run(go())


def test_focus_change_stops_batch_but_preserves_authorized_displays(env):
    async def go():
        c = env.ctl
        env.answer = "allow_control"
        first, _ = await c.observe()
        post = env.sink.post

        def switch_focus(event):
            post(event)
            env.focus = (4, 5)

        env.sink.post = switch_focus
        with pytest.raises(control.UnstableFrame, match="1 complete"):
            await c.act(first["frame_id"], ["move 2 3", 'type "unexpected"'], "focus test window")
        assert [e.kind for e in env.sink.posted] == ["mouse_move"]
        assert (await c.status())["input_displays"] == [7]
        with pytest.raises(ValueError, match="consumed"):
            await c.act(first["frame_id"], ["move 3 4"], "point after focus change")
        second, _ = await c.observe()
        await c.act(second["frame_id"], ["move 3 4"], "point after focus change")
        assert len(env.prompts) == 1
        await c.stop()

    asyncio.run(go())


@pytest.mark.parametrize("reason", ["expired", "escape", "monitor", "user"])
def test_joint_consent_cannot_survive_stop_or_takeover(env, reason):
    async def go():
        c = env.ctl
        env.answer = "allow_control"
        info, _ = await c.observe()
        if reason == "expired":
            c._deadline = c._clock.now() - 1
        elif reason == "escape":
            env.esc()
            await asyncio.sleep(0)
        elif reason == "monitor":
            c._monitor.error = "failure"
        else:
            post = env.sink.post

            def interrupt(event):
                post(event)
                env.key("mouse_down", None, 2)

            env.sink.post = interrupt
        with pytest.raises((ValueError, RuntimeError)):
            await c.act(info["frame_id"], ["move 10 10", 'type "unexpected"'], "edit test document")
        assert len(env.sink.posted) == (1 if reason == "user" else 0)
        assert not (await c.status())["input_approved"]
        assert not (await c.status())["input_displays"]
        await c.stop()

    asyncio.run(go())


@pytest.mark.parametrize(
    "failure",
    [
        "screen-denied",
        "input-denied",
        "hook",
        "moved",
        "focus",
        "user",
        "esc",
        "monitor",
        "expired",
        "changed",
        "stop",
        "wrong-display",
    ],
)
def test_refusal_or_stale_data_sends_nothing(env, failure):
    async def go():
        c = env.ctl
        if failure == "screen-denied":
            env.accept = False
        if failure == "hook":
            env.error = "No monitor"
        if failure in {"hook", "screen-denied"}:
            with pytest.raises((PermissionError, RuntimeError)):
                await c.observe()
            assert not env.grabs
            return
        info, _ = await c.observe()
        if failure == "input-denied":
            env.accept = False
        elif failure == "moved":
            env.screen = DisplayGeometry(7, 0, 0, 1920, 1080, 1.0, True)
        elif failure == "focus":
            env.focus = (5, 9)
        elif failure == "user":
            env.key("mouse_move", None, 5)
        elif failure == "esc":
            env.esc()
            await asyncio.sleep(0)
            assert env.released
        elif failure == "monitor":
            c._monitor.error = "failed"
        elif failure == "expired":
            c._snapshot.frame.t -= 61
        elif failure == "changed":
            env.color = "black"
        elif failure == "stop":
            await c.stop()
        elif failure == "wrong-display":
            env.on_target = False
        with pytest.raises((RuntimeError, ValueError)):
            await c.act(info["frame_id"], ['type "test"'], "enter a test string")
        assert not env.sink.posted
        await c.close()

    asyncio.run(go())


@pytest.mark.parametrize(
    "lines",
    [
        ["click 0 0", "click 640 0"],
        ["click 9 9", "hold mouse"],
        ["click 5 5", "wait 4000"],
        ["click 0 0"] * 9,
        ["press tab\npress enter"],
        ['open "app"'],
        ['type "shutdown.exe /s"'],
    ],
)
def test_bad_batch_never_posts_a_prefix(env, lines):
    async def go():
        c = env.ctl
        data, _ = await c.observe()
        with pytest.raises((RuntimeError, ValueError)):
            await c.act(data["frame_id"], lines, "test")
        assert not env.sink.posted
        await c.close()

    asyncio.run(go())


def test_next_risky_action_needs_approval_even_when_drive_started(env):
    async def go():
        c = env.ctl
        info, _ = await c.observe()
        await c.act(info["frame_id"], ["move 50 50"], "move pointer")
        env.accept = False
        second, _ = await c.observe()
        with pytest.raises(RuntimeError):
            await c.act(second["frame_id"], ["press ctrl+w"], "close window")
        assert "ctrl+w" in env.prompts[-1] and len(env.prompts) == 3
        assert [e.kind for e in env.sink.posted] == ["mouse_move"]
        assert env.released

    asyncio.run(go())


def test_user_intervention_during_batch_halts_and_releases_keys(env):
    async def go():
        c = env.ctl
        info, _ = await c.observe()
        post = env.sink.post

        def interrupt(event):
            post(event)
            if event.kind == "key_down":
                env.key("mouse_down", None, 2)

        env.sink.post = interrupt
        with pytest.raises(RuntimeError):
            await c.act(info["frame_id"], ["press ctrl+l", 'type "unexpected"'], "focus address bar")
        assert [e.kind for e in env.sink.posted] == ["key_down", "key_up"]
        assert env.released

    asyncio.run(go())


def test_status_is_passive_and_revocation_clears_scope(env):
    async def go():
        before = await env.ctl.status()
        assert not before["active"] and before["seconds_left"] == 0 and not env.grabs and not env.prompts
        assert before["sharing_minutes"] == [5, 15, 30, 60, 120, 240, 480]
        snap, _ = await env.ctl.observe()
        assert snap["keyboard_on_display"]
        assert 3590 < snap["session"]["seconds_left"] <= 3600
        assert not snap["session"]["input_approved"]
        await env.ctl.act(snap["frame_id"], ["move 55 45"], "move")
        assert (await env.ctl.status())["input_approved"]
        await env.ctl.stop()
        assert await env.ctl.status() == before

    asyncio.run(go())


def test_display_switch_preserves_only_selected_scope(env, monkeypatch):
    other = DisplayGeometry(8, 0, 0, 1920, 1080, 1.0, False)
    screens = [env.screen, other]
    monkeypatch.setattr(control, "list_displays", lambda: screens)
    monkeypatch.setattr("freefall.desktop.session.list_displays", lambda: screens)

    async def go():
        env.all = True
        snap, _ = await env.ctl.observe()
        await env.ctl.act(snap["frame_id"], ["move 5 5"], "point at a test icon")
        assert len(env.prompts) == 2
        env.screen = other
        snap, _ = await env.ctl.observe(8)
        assert len(env.prompts) == 2
        assert snap["session"]["displays"] == [7, 8] and not snap["session"]["input_approved"]
        await env.ctl.act(snap["frame_id"], ["move 5 5"], "point to test icon")
        assert len(env.prompts) == 3
        await env.ctl.stop()
        env.all = False
        assert (await env.ctl.observe(8))[0]["session"]["displays"] == [8]
        env.accept = False
        with pytest.raises(PermissionError):
            await env.ctl.observe(7)
        assert not (await env.ctl.status())["active"]
        assert len(env.grabs) == 5

    asyncio.run(go())


def test_unstable_capture_discards_image_but_keeps_sharing_grant(env, monkeypatch):
    original = control._grab

    def changed(display):
        env.focus = (4, 5)
        return original(display)

    async def go():
        monkeypatch.setattr(control, "_grab", changed)
        with pytest.raises(control.UnstableFrame):
            await env.ctl.observe()
        assert env.ctl._snapshot is None
        assert (await env.ctl.status())["active"]
        monkeypatch.setattr(control, "_grab", original)
        await env.ctl.observe()
        assert len(env.prompts) == 1 and not env.sink.posted
        await env.ctl.stop()

    asyncio.run(go())


def test_optional_hints_exclude_another_display(env, monkeypatch):
    async def go():
        monkeypatch.setattr(control.windows, "hints", lambda *args: {"foreground": {"title": "Fixture"}})
        assert "foreground" not in (await env.ctl.observe())[0]
        await env.ctl.stop()
        env.details = True
        assert (await env.ctl.observe())[0]["foreground"]["title"] == "Fixture"
        env.on_target = False
        info, _ = await env.ctl.observe()
        assert not info["keyboard_on_display"] and "foreground" not in info
        assert control.windows._bounds((-2020, 540, -960, 2000), env.screen, 640, 360) == [0, 180, 320, 180]
        assert control.windows._bounds((50, 50, 60, 60), env.screen, 640, 360) is None
        await env.ctl.stop()

    asyncio.run(go())


def test_stop_cancels_pending_sharing_chooser(env, monkeypatch):
    async def go():
        waiting = asyncio.Event()

        async def choose(*args):
            waiting.set()
            await asyncio.Future()

        monkeypatch.setattr(control, "_choose", choose)
        task = asyncio.create_task(env.ctl.observe())
        await waiting.wait()
        await env.ctl.stop()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not env.grabs and not (await env.ctl.status())["active"]

    asyncio.run(go())


@pytest.mark.parametrize(
    "reply",
    [
        b"{}",
        b"null",
        b'{"answer":"timeout"}',
        b'{"answer":"allow","minutes":999}',
        b'{"answer":"allow","minutes":true}',
        b'{"answer":"allow_control","minutes":0}',
        b'{"answer":"allow_control","minutes":60,"all":"true"}',
        b'{"answer":"allow_control","minutes":60,"details":1}',
        b'{"answer":"declined","minutes":480,"all":true}',
    ],
)
def test_chooser_fails_closed(monkeypatch, reply):
    class Process:
        returncode = 0

        async def communicate(self, request):
            assert b'"display": 7' in request
            return reply, None

    async def start(*args, **kwargs):
        return Process()

    monkeypatch.setattr(control.asyncio, "create_subprocess_exec", start)
    monkeypatch.setattr(control.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    display = DisplayGeometry(7, 0, 0, 1920, 1080, 1, True)
    with pytest.raises(PermissionError):
        asyncio.run(control._choose(display, [display]))
