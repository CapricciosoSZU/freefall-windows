"""Record a short request for review. Speech never starts a desktop run."""

import asyncio
import threading
from contextlib import aclosing

from ..audio import mic_chunks
from ..audio.stt import LocalWhisper, OpenAITranscription
from ..config import DEFAULT_BASE_URLS
from ..providers._http import aclose_all


async def dictate(finish: threading.Event, cancel: threading.Event, *, openai_key: str = "") -> str:
    if openai_key:
        stt = OpenAITranscription("whisper-1", openai_key, DEFAULT_BASE_URLS["openai"], language="zh")
    else:
        stt = LocalWhisper("", DEFAULT_BASE_URLS["whisper-local"], "zh", timeout_s=30)
    try:
        data = bytearray()
        async with aclosing(mic_chunks()) as source:
            while not cancel.is_set() and not finish.is_set() and len(data) < 30 * 32000:
                try:
                    async with asyncio.timeout(2):
                        chunk, rate = await anext(source)
                except TimeoutError:
                    raise RuntimeError("麦克风没有响应，请检查 Windows 麦克风权限。") from None
                data.extend(chunk)
        if cancel.is_set():
            return ""
        if len(data) < 8000:
            raise ValueError("录音太短，请重试。")
        pending = asyncio.create_task(stt.transcribe(bytes(data), rate))
        try:
            while not pending.done():
                if cancel.is_set():
                    return ""
                await asyncio.wait({pending}, timeout=0.1)
            text = pending.result()
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        if not text.strip():
            raise ValueError("未识别到语音，请重试。")
        return text.strip()
    finally:
        await aclose_all()
