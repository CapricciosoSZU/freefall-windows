"""Find only the CLI inside the registered Microsoft Store package.

The Windows package manager supplies both the origin and the installation
directory. Never search PATH, run an npm shim, or trust a user-supplied path.
"""

from __future__ import annotations

import ctypes as ct
from pathlib import Path

_FAMILY = "OpenAI.Codex_2p2nqsd0c76g0"
_STORE = 3  # appmodel.h, PackageOrigin_Store
_MORE = 122  # ERROR_INSUFFICIENT_BUFFER


def _packages():
    k = ct.WinDLL("kernel32")
    origin_of = ct.WinDLL("kernelbase").GetStagedPackageOrigin
    count, size = ct.c_uint32(), ct.c_uint32()
    if k.GetPackagesByPackageFamily(_FAMILY, ct.byref(count), None, ct.byref(size), None) != _MORE:
        return
    names = (ct.c_wchar_p * count.value)()
    buf = ct.create_unicode_buffer(size.value)
    if k.GetPackagesByPackageFamily(_FAMILY, ct.byref(count), names, ct.byref(size), buf):
        return
    for name in names[: count.value]:
        origin = ct.c_int()
        if not name or origin_of(name, ct.byref(origin)) or origin.value != _STORE:
            continue
        size = ct.c_uint32()
        if k.GetPackagePathByFullName(name, ct.byref(size), None) != _MORE:
            continue
        path = ct.create_unicode_buffer(size.value)
        if not k.GetPackagePathByFullName(name, ct.byref(size), path) and path.value:
            yield Path(path.value)


def store_codex(explicit: str = "") -> str | None:
    try:
        for root in _packages():
            exe = root / "app" / "resources" / "codex.exe"
            if explicit and Path(explicit) != exe:
                continue
            if root.is_absolute() and exe.is_file() and exe.resolve(strict=True) == exe:
                return str(exe)
    except (AttributeError, OSError, RuntimeError, ValueError):
        pass
    return None


def child_environment(env: dict[str, str], codex: str) -> dict[str, str]:
    # Avoid PATHEXT, arbitrary PATH entries, and the parent's model API keys.
    keep = {"USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "SYSTEMROOT", "WINDIR", "USERNAME"}
    trimmed = {key: value for key, value in env.items() if key.upper() in keep}
    system = ct.create_unicode_buffer(32768)
    if not 0 < ct.WinDLL("kernel32").GetSystemDirectoryW(system, len(system)) < len(system):
        raise OSError("Windows system directory unavailable")
    trimmed["PATH"] = f"{Path(codex).parent};{system.value}"
    return trimmed
