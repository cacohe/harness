# Windows Desktop Distribution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 Windows 10/11 x64 提供签名、可追溯、可安全升级的 Harness 桌面安装包。

**Architecture:** 保留 Electron 与冻结 Python 后端；发布任务从受保护标签构建并检查签名后上传 GitHub Release。先守住数据升级边界，再让 Electron 管理后端和应用内更新。

**Tech Stack:** GitHub Actions、PowerShell、Python 3.11、PyInstaller、Electron 45、electron-builder、NSIS、SQLite。

**Spec:** `docs/superpowers/specs/2026-12-11-windows-distribution-design.md`

## Global Constraints

- 正式支持 Windows 10/11 x64；不在本轮添加 macOS、Linux 或 ARM64 安装包。
- 未配置有效签名凭据时，不得发布正式安装包。
- 保留现有本地 API、会话、项目权限与凭据位置。
- PR 构建不得访问签名或 Release 发布凭据。

## Review Focus

- 标签版本与 Python／Electron 版本不一致时发布失败。
- 缺少或无效签名时发布失败，不能退化为未签名发布。
- 运行中更新不得终止活动任务或丢失未发送草稿。
- 数据库迁移中断后必须可恢复，不能启动空状态。
- 旧版本不得直接写入新版本数据库。

---

### Task 1: 版本一致性与发布输入验证

**Files:** Create `scripts/check_desktop_release.py`; create `tests/unit/desktop/test_release_metadata.py`; modify `scripts/build-windows-desktop.ps1`.

**Interfaces:** `check_release(tag: str, project_version: str, desktop_version: str) -> None`；构建脚本调用同一版本检查。

- [ ] 先写版本不一致、非法标签和匹配成功的测试，运行并确认失败。
- [ ] 实现版本校验并接入构建脚本，运行测试及 Ruff。
- [ ] 提交独立变更。

### Task 2: 签名与 Release 工作流

**Files:** Create `.github/workflows/windows-release.yml`; create `scripts/sign-windows-desktop.ps1`; create `scripts/verify-windows-signatures.ps1`; modify `docs/windows-desktop-preview.md`.

**Interfaces:** 只接受 `vX.Y.Z` 或 `vX.Y.Z-beta.N` 标签；签名脚本读受保护 CI secret；验证脚本对后端、Electron 和安装器逐一检查发布者与签名状态。

- [ ] 增加可执行的工作流静态检查，先确认缺少签名步骤时失败。
- [ ] 实现隔离的发布构建、签名验证、安装冒烟测试和 Release 上传；无签名凭据即失败。
- [ ] 更新下载与签名说明，运行工作流静态检查和现有打包相关测试。
- [ ] 提交独立变更。

### Task 3: 数据升级保护

**Files:** Create `src/service/upgrade.py`; create `tests/unit/service/test_upgrade.py`; modify `src/desktop/packaged_main.py` and release文档。

**Interfaces:** 启动前校验数据版本；涉及 schema 变化时对三个 SQLite 文件与产物创建一致备份并使用显式迁移，失败则保留可诊断的旧数据。

- [ ] 写版本不兼容、备份失败和中断恢复测试并观察失败。
- [ ] 实现最小的升级门禁和备份接口；当前 schema 无变化时不执行迁移。
- [ ] 跑单元、集成、类型与格式检查，提交独立变更。

### Task 4: 更新生命周期与用户控制

**Files:** Modify `desktop/main.cjs`, `desktop/preload.cjs`, `desktop/package.json`, `src/desktop/launcher.py`, `src/desktop/packaged_main.py`; add update tests and UI controls in `desktop/ui/src/`.

**Interfaces:** Electron 管理后端子进程；更新检查只读取受信任 stable/beta 渠道，签名核验失败时停止；安装前等待活动运行结束并关闭后端。

- [ ] 写端到端生命周期测试并观察失败。
- [ ] 实现后端启动、退出、更新等待与错误恢复。
- [ ] 运行桌面测试及冻结应用冒烟测试，提交独立变更。

### Task 5: 发布验收与文档

**Files:** Modify `.github/workflows/windows-release.yml`, `docs/windows-desktop-preview.md`, `README.zh-CN.md`; add Windows 升级验收脚本。

**Interfaces:** beta 发布后在干净 Windows 10/11 x64 机器完成安装、模型配置、项目授权、审批、重启、升级、卸载与数据恢复检查，记录证据后才允许 stable。

- [ ] 写验收脚本的失败路径检查并观察失败。
- [ ] 实现发布门禁与用户文档。
- [ ] 运行完整 CI、Windows 安装与升级测试；提交独立变更。
