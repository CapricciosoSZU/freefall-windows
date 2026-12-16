# Freefall for Windows

**English** · [简体中文](README.zh-CN.md) · [Contributors / 贡献者](CONTRIBUTORS.md) · [MIT](LICENSE)

Use a Windows desktop from Codex through five local MCP tools. Pick a display, inspect a screenshot, and approve mouse and keyboard control when you need it. This fork also includes a standalone Chinese desktop client with offline preview, voice input and a portable build.

Based on [Freefall 0.2.0](https://github.com/walidboulanouar/freefall/tree/49a36d7b450b8f146618f6f240d7ba27dfef876b). This is an independent Windows fork. See [upstream documentation](UPSTREAM.md) for the original clients.

## Choose a way to run it

| Goal | Start here |
| --- | --- |
| Let Codex work on a visible Windows desktop | Follow the MCP setup below |
| Preview a command or give the standalone client a task | [Desktop guide in Chinese](clients/windows/DESKTOP.md) |
| Build a portable executable | [Windows build guide](clients/windows/README.md#windows-desktop-edition) |

### Install the MCP server

Use Windows x64, Git, Python 3.14 with Tcl/Tk, and an installed Codex CLI. Run PowerShell as your regular user. For a fresh install choose an unused environment directory.

```powershell
git clone --branch windows-desktop https://github.com/CapricciosoSZU/freefall-windows.git
Set-Location freefall-windows
$root = Join-Path $HOME ".codex\tools\freefall-windows"
py -3.14 -m venv $root
$python = Join-Path $root "Scripts\python.exe"
& $python -c "import tkinter"
& $python -m pip install --only-binary=:all: --require-hashes --no-deps -r scripts/brain-lock-windows.txt
& $python -m pip install --no-deps --no-build-isolation --no-index .
codex mcp add freefall -- $python -I -B -X utf8 -m freefall.desktop.mcp
codex mcp get freefall
```

Open a new Codex conversation. Ask for **Freefall status and displays only**. A successful check lists monitors and shows `active: false` before sharing. For clients with short timeouts, allow 120 seconds for tool calls. To prefer Freefall, add a line such as “For Windows desktop tasks use the local Freefall MCP and stop sharing when done” to your own `AGENTS.md`.

### First session

1. Open a blank text editor on the intended screen. Hide private content. Ask Codex to observe that screen with Freefall.
2. In **Freefall · Codex**, choose a duration (default 60 minutes, maximum 480). Only the requested display is selected initially. To include all listed displays, enable display switching. Choose **Share and control** to approve screenshots and ordinary foreground input on the selected displays together. Choose **Share only** to review input separately on first use and after switching displays. Closing the dialog or waiting 90 seconds declines sharing.
3. Bring the editor to the front within two seconds, then let the screen settle. Changes in focus or screen content require a fresh observation. Routine input on approved displays keeps its grant. Actions flagged for review still need individual confirmation, with a 55-second timeout. Grants expire when sharing ends or the connection closes.
4. Verify the result in the next screenshot. Ask Codex to call `freefall_stop` when finished. **Press Esc twice within one second to stop** during an active session. Manual input interrupts a running batch.

### Tool reference

| Tool | Result |
| --- | --- |
| `freefall_displays` | Display IDs, sizes and primary flag. No screenshot. |
| `freefall_status` | Time remaining, shared displays, displays approved for input (`input_displays`), hints and supported commands. |
| `freefall_observe` | One full-display JPEG, a frame ID, keyboard location check and optional window hints. Display 0 selects the primary monitor. |
| `freefall_act` | One to eight commands with a stated intent. A frame is single-use and expires within 60 seconds. |
| `freefall_stop` | Ends this connection's grant, invalidates the frame and releases held input. |

Commands use the returned JPEG coordinates. Examples include `move 200 150`, `click 200 150 right`, `double 200 150`, `scroll 400 300 0 480`, `drag 80 90 340 250`, `press ctrl+a`, `type "Hello"` and `wait 250`. Use a separate observation after focus changes. A failed batch may already have executed some commands. Inspect the new state before doing anything else.

### Scope and privacy

The MCP process uses local standard I/O. The host receives each requested screenshot and can send it to the model. The optional metadata includes the foreground title and rectangles of supported visible Win32 controls. The hints exclude child text and field values, but the screenshot itself may show them. Never include secrets in commands. Handle sign-in, verification and consent yourself.

This build uses visible pixels and foreground input. It has no browser DOM bridge, background window control, system audio recorder or complete accessibility tree. Modern WinUI and browser windows can report few controls. The standalone client has its own settings. MCP permissions do not carry over to it.

### Troubleshooting

- **Missing status tool** — Start a fresh Codex connection after upgrading. Check that `codex mcp get freefall` points to the environment you installed.
- **Wrong keyboard target** — Check `keyboard_on_display`. Focus a visible target, observe again and check the destination before typing.
- **Moving screen or expired frame** — Wait for the user to finish. Observe again. A discarded capture does not end an otherwise valid sharing session. Respect refusals and manual takeover.
- **No dialog** — Check the requested display and use Alt+Tab to locate **Freefall · Codex**. Confirm the Python environment includes Tk. A timeout grants no access.

### Development and removal

After installing the project and dev dependencies, run the desktop tests from the repository root.

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m pytest tests/test_freefall_control.py tests/test_desktop_transport.py tests/test_windows_desktop.py
```

To upgrade an existing environment, stop sharing and repeat the local package install with `--force-reinstall`. Start a fresh client connection. To remove the registration, run `codex mcp remove freefall` and remove any local tool preference you added.

See [the contributor guide](CONTRIBUTING.md) and [the credits for this fork](CONTRIBUTORS.md).
