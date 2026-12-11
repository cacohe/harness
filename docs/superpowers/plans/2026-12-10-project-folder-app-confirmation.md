# Project Folder App Confirmation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 保留系统目录选择器，将 Project 授权确认和可操作错误改为 Harness 应用内体验，并保持路径只由 Electron main process 控制。

**Architecture:** `project-control.cjs` 在单次 main-process 调用中持有所选路径，并调用 `project-consent.cjs` 创建隔离的应用内模态 `BrowserWindow`。preload 只暴露选择 Project 的窄 IPC，workbench renderer 不接收路径或授权能力。服务端只对白名单中的 Project 校验失败暴露安全提示。

**Tech Stack:** Electron CommonJS、React 19、TypeScript、Vitest、Node test runner、FastAPI、pytest

**Spec:** `docs/superpowers/specs/2026-12-10-project-folder-app-confirmation-design.md`

## Global Constraints

- Windows 原生目录选择器必须保留。
- renderer 不得向 main process 提交文件系统路径。
- 确认窗必须隔离于 workbench renderer，并绑定调用它的父窗口。
- 关闭确认窗、关闭父窗口或超时必须拒绝授权。
- 未知服务端异常不得泄露内部细节。
- 所有行为修改必须先有失败测试。

## Review Focus

- workbench renderer 不得获得授权 IPC、选择 ID或所选路径。
- 只有隔离确认窗的明确批准导航可以产生 POST。
- 关闭确认窗、关闭父窗口或超时不得产生 POST。
- IPC 包装错误不得把 `Error invoking remote method` 展示给用户。
- 包含 Harness service data 的父目录必须返回具体、可操作提示。

---

### Task 1: Electron 隔离确认生命周期

**Files:**
- Modify: `desktop/project-control.cjs`
- Modify: `desktop/project-control.test.cjs`
- Create: `desktop/project-consent.cjs`
- Create: `desktop/project-consent.test.cjs`
- Modify: `desktop/main.cjs`
- Modify: `desktop/preload.cjs`

**Interfaces:**
- Produces: `chooseProject(token): { project } | { cancelled: true }`、仅由 main process 调用的 `confirmProjectFolder(root)`
- Consumes: Electron `dialog.showOpenDialog` 与现有 native-control request

- [x] 先添加确认、取消、关闭父/子窗口和超时的失败测试。
- [x] 运行目标 Node tests，确认因隔离确认模块不存在而失败。
- [x] 实现无脚本隔离确认窗、生命周期清理和单一 IPC/preload 方法。
- [x] 运行目标 Node tests，确认通过。
- [ ] 提交最终安全修订。

### Task 2: 应用内授权确认与错误整理

**Files:**
- Modify: `desktop/ui/src/app/ProjectsPanel.tsx`
- Modify: `desktop/ui/src/app/ProjectsPanel.test.tsx`
- Modify: `desktop/ui/src/desktop.d.ts`
- Modify: `desktop/ui/src/app/app.css`

**Interfaces:**
- Consumes: Task 1 的 `chooseProject(token)` preload API
- Produces: Projects 列表更新和可读错误提示；确认 UI 不在 workbench renderer 内

- [x] 添加创建、取消和 IPC 错误清理测试。
- [x] 运行目标 Vitest，确认预期失败。
- [x] 实现单次 `chooseProject(token)` 调用和错误清理。
- [x] 运行目标 Vitest，确认通过。

### Task 3: Project 校验错误映射

**Files:**
- Modify: `src/service/api.py`
- Modify: `tests/integration/test_live_projects.py`

**Interfaces:**
- Consumes: `LocalService.add_project()` 的 `ValueError`
- Produces: 白名单化 `invalid_project` API 错误消息

- [x] 添加包含 service data 的父目录、目录不存在及未知错误的安全消息测试。
- [x] 运行目标 pytest，确认当前返回通用消息。
- [x] 在 `/projects` 路由边界实现白名单错误映射。
- [x] 运行目标 pytest，确认通过。

### Task 4: 全量验证与真机流程

**Files:**
- Modify only if a failing verification exposes a covered regression.

**Interfaces:**
- Consumes: Tasks 1-3 的完整流程
- Produces: 构建、自动化测试和 Windows 真机验证证据

- [x] 运行 desktop Node tests、UI 全量 test/typecheck/lint/build、相关 Python tests。
- [x] 启动隔离 worktree 的 Harness 桌面端。
- [ ] 真机验证选择目录、应用内取消、应用内授权、具体错误及无原生授权框。
- [x] 完成整分支代码审查并处理 Critical/Important 问题。
