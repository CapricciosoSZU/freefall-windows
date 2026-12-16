"""Smoke test the frozen UI and dynamically imported components without desktop input."""

import asyncio
import tempfile

from ..providers import chatgpt
from .session import MODELS, OFFLINE, Request, _provider


def smoke(app, check_codex=False) -> int:
    import mss.windows  # noqa: F401
    import sounddevice  # noqa: F401

    root = app.root
    root.withdraw()
    root.update_idletasks()
    if not app.displays:
        return 2
    with tempfile.TemporaryDirectory(prefix="freefall-test-") as tmp:
        for vendor, (_, model) in MODELS.items():
            if vendor in OFFLINE:
                continue
            req = Request(vendor, "test", app.displays[0], model or "default")
            provider = _provider(req, tmp)
            if check_codex and vendor == "chatgpt":

                async def preflight(client):
                    try:
                        async with asyncio.timeout(35):
                            await client.warm()
                    finally:
                        await chatgpt.close_all()

                asyncio.run(preflight(provider))
    app.provider.current(list(MODELS).index("demo"))
    app._provider_changed()
    app.start()
    status = 1

    def check():
        nonlocal status
        if app.running:
            root.after(100, check)
            return
        if "已模拟移动、点击和中文输入" in app.log.get("1.0", "end") and not app.live.get():
            status = 0
        root.destroy()

    root.after(100, check)
    root.after(10000, app.close)
    root.mainloop()
    return status
