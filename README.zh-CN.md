# Windows 版 Freefall

[English](README.md) · **简体中文** · [贡献者](CONTRIBUTORS.md) · [MIT 许可证](LICENSE)

通过本地 MCP 服务让 Codex 查看指定显示器，并在你确认后操作鼠标和键盘。仓库还提供独立的中文桌面客户端，支持离线预演、语音输入和便携版打包。

本项目是基于 [Freefall 0.2.0](https://github.com/walidboulanouar/freefall/tree/49a36d7b450b8f146618f6f240d7ba27dfef876b) 的独立 Windows 分支。[上游文档](UPSTREAM.md)介绍了原版客户端。

## 选择使用方式

| 需求 | 入口 |
| --- | --- |
| 在 Codex 对话里直接操作 Windows | 按下文安装 MCP 服务 |
| 在独立窗口预演或执行任务 | [中文桌面版指南](clients/windows/DESKTOP.md) |
| 自行构建便携版程序 | [Windows 打包说明](clients/windows/README.md#windows-desktop-edition) |

## 安装 MCP 服务

准备 Windows x64、Git、带 Tcl/Tk 的 Python 3.14 和 Codex CLI。请用普通用户权限打开 PowerShell。首次安装请选用空的虚拟环境目录。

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

新开一个 Codex 对话，先试一句“请只检查 Freefall 状态和显示器列表”。正常情况下能看到屏幕编号，授权前 `active` 为 `false`。如果客户端的工具超时较短，建议设为 120 秒。想让 Codex 优先使用它，可以在自己的 `AGENTS.md` 里写上“Windows 桌面操作优先用本地 Freefall MCP，任务结束时停止共享”。

## 第一次授权

1. 在目标屏幕上打开空白文本编辑器，先隐藏隐私内容。让 Codex 用 Freefall 查看这块屏幕。
2. 在 **Freefall · Codex** 选择本次时长，默认 60 分钟，最长 480 分钟。默认仅共享当前屏幕。需要双屏时勾选允许在列出的显示器之间切换。点 **共享并控制** 可一次授权所选屏幕上的截图和常规键鼠操作。点 **仅共享** 会在首次操作键鼠和切屏后首次输入时另行询问。关闭弹窗或等待 90 秒会拒绝本次共享。
3. 在 2 秒内切回目标窗口，随后让画面稳定。窗口切换或画面变化时，需重新观察才可继续操作。已授权范围内的一般输入可继续使用本次授权。触发安全确认的操作仍需单独审核，55 秒未回应会拒绝。授权仅在这次连接的共享期间有效，停止或到期后清除。
4. 查看操作后的新截图，完成后请 Codex 调用 `freefall_stop`。**共享期间可在一秒内连按两次 Esc 停止**。正在执行一批动作时，手动接管会中断输入。

## 五个工具

| 工具 | 作用 |
| --- | --- |
| `freefall_displays` | 返回显示器编号、分辨率和主屏标记，无需截图。 |
| `freefall_status` | 查看剩余时长、共享屏幕、已允许键鼠的屏幕（`input_displays`）、控件提示和支持的命令。 |
| `freefall_observe` | 返回一张整屏 JPEG、帧编号、键盘焦点位置和可选的窗口信息。编号 0 表示主屏。 |
| `freefall_act` | 每次提交 1 至 8 条指令及操作意图，帧编号只能用一次，最长有效 60 秒。 |
| `freefall_stop` | 结束当前连接的授权，作废截图编号并释放按键。 |

指令使用返回的 JPEG 像素坐标。支持移动 `move 200 150`、点击 `click 200 150 right`、双击 `double 200 150`、滚动 `scroll 400 300 0 480`、拖动 `drag 80 90 340 250`、快捷键 `press ctrl+a`、输入 `type "你好"` 和等待 `wait 250`。切换焦点后先重新观察。报错时部分指令可能已经生效，应先核对画面，避免重复操作。

## 隐私和适用范围

MCP 进程使用本地标准输入输出。每次请求的整屏截图会交给宿主，宿主可能将其发送给模型。可选的控件提示提供前台标题和部分可见 Win32 控件的位置。提示不会读取子控件文本和输入框的值，截图本身仍可能包含这些内容。请亲自处理登录、验证和授权，避免在指令中写入密码或密钥。

当前版本依赖可见画面和前台键鼠输入。没有浏览器 DOM 接口、后台窗口控制、系统音频录制或完整的无障碍控件树。WinUI 应用和浏览器可能只返回少量控件。独立桌面客户端单独授权。

## 常见问题

- **看不到状态工具**　升级后新开 Codex 对话，用 `codex mcp get freefall` 检查程序路径是否指向刚安装的虚拟环境。
- **键盘焦点在另一块屏幕**　查看 `keyboard_on_display`。先点击可见的目标窗口，再重新截图确认输入位置。
- **前台变化或截图过期**　等用户完成操作后再观察。画面变化导致的截图作废会保留仍有效的共享授权。用户拒绝或手动接管后应停止操作。
- **找不到弹窗**　在目标显示器上查看，或按 Alt+Tab 找到 **Freefall · Codex**。确认该虚拟环境支持 Tk。超时不会授权。

## 测试、升级与移除

安装项目及开发依赖后，在仓库根目录执行以下测试。

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m pytest tests/test_freefall_control.py tests/test_desktop_transport.py tests/test_windows_desktop.py
```

升级时先停止共享，在本地安装命令中加入 `--force-reinstall`，然后新建客户端连接。移除时运行 `codex mcp remove freefall`，并删除之前自行添加的工具偏好。

另见[开发贡献指南](CONTRIBUTING.md)和[本分支贡献说明](CONTRIBUTORS.md)。
