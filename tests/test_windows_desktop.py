"""Exercise desktop planning and consent with memory-only frames and input sinks."""

import asyncio
import sys
import threading
from types import SimpleNamespace

import pytest
from PIL import Image
from brain_host import as_brain_host

from freefall.act.quartz import DryRunBackend
from freefall.desktop import session as desktop
from freefall.desktop import voice, windows
from freefall.desktop.session import Confirmation, DesktopConfig, Request, Session, shortcut
from freefall.providers import _codex_windows, chatgpt
from freefall.providers.fake import FakeProvider
from freefall.types import DisplayGeometry

DISPLAY = DisplayGeometry(2, -1920, 80, 1920, 1080, 1.0, False)


@pytest.fixture(autouse=True)
def windows_keys(monkeypatch):
    as_brain_host(monkeypatch, "windows")


def fail(*args, **kw):
    pytest.fail("unexpected external call or desktop access")


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("向下滚动", "scroll 640 360 0 360"),
        ("输入 你好，世界！", 'type "你好，世界！"'),
        ('输入 a"b', 'type "a\\"b"'),
        ("下一标签页", "press control+tab"),
        ("press ctrl+l", "press control+l"),
    ],
)
def test_chinese_shortcuts(text, line):
    assert shortcut(text) == line


@pytest.mark.parametrize(
    "text", ["输入 a\npress ctrl+t", "输入 a\rpress return", "open https://example.com", "帮我找文件"]
)
def test_offline_never_routes_an_unknown_task_to_a_model(text):
    with pytest.raises(ValueError):
        shortcut(text)


def test_desktop_demo_needs_no_screen_model_monitor_or_input(monkeypatch):
    for name in ("list_displays", "get_provider", "UserInputMonitor", "CheckedScreen"):
        monkeypatch.setattr(desktop, name, fail)
    monkeypatch.setattr("freefall.act.backend.live_backend", fail)
    lines = []
    result = asyncio.run(Session(Request("demo", "", DISPLAY), lines.append).run())
    assert result.status == "done" and result.commands == 4
    assert any("你好" in line for line in lines)
    with pytest.raises(ValueError):
        asyncio.run(Session(Request("demo", "", DISPLAY, live=True), fail).run(consent=True))


def test_default_refuses_screen_or_input_without_consent(monkeypatch):
    monkeypatch.setattr(desktop, "_provider", fail)
    for request in (Request("chatgpt", "test", DISPLAY), Request("instant", "全选", DISPLAY, live=True)):
        with pytest.raises(PermissionError):
            asyncio.run(Session(request, fail).run())


def test_secrets_are_scoped_to_the_visible_service(monkeypatch):
    monkeypatch.setenv("FREEFALL_OPENAI_BASE_URL", "https://unexpected.invalid")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "unrelated")
    req = Request("openai", "test", DISPLAY, "model", "short")
    cfg = DesktopConfig(req)
    assert "short" not in repr(req) and "short" not in req.clean("short error")
    assert cfg.api_key("openai") == "short"
    assert cfg.base_url("openai") == "https://api.openai.com/v1"
    assert cfg.base_url("openai") in req.disclosure()
    assert DesktopConfig(Request("ollama", "test", DISPLAY)).api_key("openai-compatible") is None


@pytest.fixture
def mock_desktop(monkeypatch):
    seen = []
    input_sink = DryRunBackend()
    monitor = SimpleNamespace(error=None, stop=lambda: seen.append("unhook"))
    monitor.start = lambda: monitor
    monkeypatch.setattr(desktop, "SWITCH_SECONDS", 0)
    monkeypatch.setattr(desktop, "UserInputMonitor", lambda *a, **kw: monitor)
    monkeypatch.setattr(desktop, "list_displays", lambda: [DISPLAY])
    monkeypatch.setattr(desktop, "cursor_position", lambda: (-20, 10))
    monkeypatch.setattr(desktop, "make_input_backend", lambda live: input_sink)
    monkeypatch.setattr(windows, "foreground", lambda: (1, 2))
    monkeypatch.setattr(windows, "modifiers_down", lambda: False)
    monkeypatch.setattr(desktop, "make_backend", fail)
    return input_sink.posted, monitor, seen


def test_live_offline_maps_second_monitor_without_a_capture(mock_desktop):
    posted, _, seen = mock_desktop
    request = Request("instant", "向下滚动", DISPLAY, live=True)
    result = asyncio.run(Session(request, lambda _: None).run(consent=True))
    assert result.status == "done"
    assert posted[-1].kind == "scroll" and posted[-1].dy < 0
    assert abs(posted[-1].x + 960) < 1 and abs(posted[-1].y - 620) < 1
    assert seen == ["unhook"]


@pytest.mark.parametrize("failure", ["monitor", "display", "foreground", "modifiers"])
def test_live_fails_closed(mock_desktop, monkeypatch, failure):
    posted, monitor, _ = mock_desktop
    if failure == "monitor":
        monitor.error = "unable to start"
    elif failure == "display":
        monkeypatch.setattr(desktop, "list_displays", list)
    elif failure == "foreground":
        monkeypatch.setattr(windows, "foreground", lambda: None)
    else:
        monkeypatch.setattr(windows, "modifiers_down", lambda: True)
    with pytest.raises(RuntimeError):
        asyncio.run(Session(Request("instant", "复制", DISPLAY, live=True), fail).run(consent=True))
    assert posted == []


@pytest.mark.parametrize("reply", ["allow", "deny", "changed"])
def test_gate_asks_before_close_and_rechecks_focus(mock_desktop, monkeypatch, reply):
    posted, _, seen = mock_desktop
    focus = [(1, 2)]
    monkeypatch.setattr(windows, "foreground", lambda: focus[0])

    def answer(item):
        if isinstance(item, Confirmation):
            seen.append(item.text)
            assert posted == []
            item.answer = reply != "deny"
            if reply == "changed":
                focus[0] = (3, 4)
            item.ready.set()

    req = Request("instant", "press ctrl+w", DISPLAY, live=True)
    result = asyncio.run(Session(req, answer).run(consent=True))
    assert "press control+w" in seen[0]
    assert (result.status == "done") == (reply == "allow")
    assert bool(posted) == (reply == "allow")


def test_visual_session_passes_only_a_synthetic_frame(mock_desktop, monkeypatch):
    posted, _, seen = mock_desktop

    class Screen:
        name = "fixture"

        def grab(self, display, edge):
            assert display == DISPLAY
            return Image.new("RGB", (320, 180))

    provider = FakeProvider(script='say "找到搜索框"\ndone "完成"\n')
    monkeypatch.setattr(desktop, "make_backend", lambda name: Screen())
    monkeypatch.setattr(desktop, "get_provider", lambda *a: provider)
    result = asyncio.run(Session(Request("ollama", "查找", DISPLAY, "fixture"), seen.append).run(consent=True))
    assert result.status == "done" and provider.calls[0]["images"] == 1
    assert any("找到搜索框" in line for line in seen)
    assert posted == [] and seen[-1] == "unhook"


def test_cancel_interrupts_a_pending_model_and_closes_resources(mock_desktop, monkeypatch):
    posted, _, seen = mock_desktop
    started = asyncio.Event()

    class Never:
        async def warm(self):
            started.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(desktop, "get_provider", lambda *a: Never())
    s = Session(Request("chatgpt", "test", DISPLAY, live=True), seen.append)

    async def go():
        async with asyncio.timeout(2):
            task = asyncio.create_task(s.run(consent=True))
            await started.wait()
            s._intervene("mouse_move", None, 0)
            return await task

    assert asyncio.run(go()).status == "stopped"
    assert not posted and seen[-1] == "unhook"


def test_store_registration_is_required_even_with_an_explicit_binary(tmp_path, monkeypatch):
    exe = tmp_path / "app" / "resources" / "codex.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"fixture")
    monkeypatch.setattr(chatgpt, "_WINDOWS", True)
    env = {"PATH": str(exe.parent)}
    monkeypatch.setattr(_codex_windows, "_packages", lambda: [])
    assert chatgpt.find_codex(env=env) is None
    assert _codex_windows.store_codex(str(exe)) is None
    monkeypatch.setattr(_codex_windows, "_packages", lambda: [tmp_path])
    assert chatgpt.find_codex(env=env) == str(exe)
    assert chatgpt.find_codex(env={"FREEFALL_CODEX_BIN": "codex.exe"}) is None
    assert chatgpt.find_codex(env={"FREEFALL_CODEX_BIN": str(tmp_path / "codex.exe")}) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows system directory")
def test_store_child_environment_excludes_model_keys():
    env = chatgpt.child_env(
        r"C:\Apps\Codex\codex.exe",
        {
            "USERPROFILE": r"C:\mock",
            "SYSTEMROOT": r"C:\Windows",
            "OPENAI_API_KEY": "fake",
            "PATH": r"C:\other",
        },
    )
    assert env["USERPROFILE"] == r"C:\mock"
    assert "OPENAI_API_KEY" not in env and "other" not in env["PATH"]


@pytest.mark.parametrize("cancelled", [True, False])
def test_recording_is_reviewed_before_running(monkeypatch, cancelled):
    cancel, finish = threading.Event(), threading.Event()

    async def chunks():
        (cancel if cancelled else finish).set()
        yield bytes(32000), 16000

    async def transcribe(self, data, rate):
        assert not cancelled and len(data) == 32000 and rate == 16000
        return "向下滚动"

    monkeypatch.setattr(voice, "mic_chunks", chunks)
    monkeypatch.setattr(voice.LocalWhisper, "transcribe", transcribe)
    assert asyncio.run(voice.dictate(finish, cancel)) == ("" if cancelled else "向下滚动")
