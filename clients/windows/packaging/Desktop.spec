"""Build a portable, windowed client from the existing Python backends."""

import importlib.metadata
from pathlib import Path
import sys

root = Path(SPECPATH).resolve().parents[2]
datas = [(str(root / "assets/freefall-logo-light.png"), "assets")]
for name in ("Pillow", "mss", "httpx", "httpcore", "anyio", "idna", "h11", "certifi",
             "sounddevice", "cffi", "pycparser", "typing_extensions", "click"):
    dist = importlib.metadata.distribution(name)
    for file in dist.files or ():
        if "license" in file.name.lower() or "copying" in file.name.lower():
            datas.append((str(dist.locate_file(file)), f"licenses/{name}"))
datas.append((str(Path(sys.base_prefix) / "LICENSE.txt"), "licenses/python"))

a = Analysis(
    [str(root / "src/freefall/desktop/__main__.py")],
    pathex=[str(root / "src")],
    datas=datas,
    hiddenimports=["mss.windows", "_cffi_backend"] + [
        "freefall.providers." + mod
        for mod in ("anthropic", "gemini", "openai_compatible", "openai_responses", "openrouter")
    ],
    excludes=["pytest", "onnxruntime", "onnx_asr", "numpy", "mcp", "pygments", "rich"],
)
# sounddevice ships ports for several architectures and optional ASIO.
binaries = [row for row in a.binaries if "libportaudio" not in row[0] or row[0].endswith("libportaudio64bit.dll")]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="Freefall", console=False,
    icon=str(root / "app/Resources/AppIcon.icns"), upx=False,
)
data = [row for row in a.datas if not row[0].endswith(".dylib")]
coll = COLLECT(exe, binaries, data, name="Freefall", upx=False)
