# Contributors · 贡献者

[English guide](README.md) · [中文指南](README.zh-CN.md) · [License](LICENSE)

## Upstream · 上游项目

[Walid Boulanouar and the Freefall contributors](https://github.com/walidboulanouar/freefall/graphs/contributors) built the original agent, command protocol, platform backends, safety checks and tests. This Windows edition builds on [commit 49a36d7](https://github.com/walidboulanouar/freefall/commit/49a36d7b450b8f146618f6f240d7ba27dfef876b). The original MIT notice is preserved.

原版智能体、指令协议、平台后端、安全检查和测试来自 Freefall 上游贡献者。本分支保留上游项目历史和 MIT 许可声明。

## Windows fork · Windows 分支

**[CapricciosoSZU](https://github.com/CapricciosoSZU)** maintains this fork, defined the Windows and Codex integration goals, reported issues with multi-display consent and specified bilingual public documentation.

**CapricciosoSZU** 负责本分支维护，提出 Windows 与 Codex 的集成需求，反馈了双屏授权弹窗问题，并确定中英双语开源文档的要求。

**OpenAI Codex** provided AI-assisted implementation and testing. Its contributions to this revision include the sharing dialog, selectable session duration and display scope, foreground control hints, the status tool, stale-frame handling, regression tests, bilingual documentation and release checks.

**OpenAI Codex** 参与本次代码实现和验证，具体包括共享授权窗口、时长与屏幕范围选择、前台控件提示、状态查询、失效截图处理、回归测试、中英文文档和发布检查。

The Windows desktop client and initial MCP bridge were already present in the working tree before this revision. The fork is maintained independently of OpenAI and the upstream project.

此次修订前，工作区内已有 Windows 桌面客户端和初版 MCP 接口。本分支独立维护。
