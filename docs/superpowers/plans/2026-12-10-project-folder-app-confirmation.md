# Project Folder App Confirmation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 保留系统目录选择器，将 Project 授权确认和可操作错误改为 Harness 应用内体验，并保持路径只由 Electron main process 控制。

**Architecture:** `project-control.cjs` 维护短期、一次性的 pending selections；preload 暴露选择、确认、取消三个窄 IPC。React `ProjectsPanel` 负责应用内确认状态，服务端只对白名单中的 Project 校验失败暴露安全提示。

**Tech Stack:** Electron CommonJS、React 19、TypeScript、Vitest、Node test runner、FastAPI、pytest

**Spec:** `docs/superpowers/specs/2026-12-10-project-folder-app-confirmation-design.md`

## Global Constraints

- Windows 原生目录选择器必须保留。
- renderer 不得向 main process 提交文件系统路径。
- selection 必须一次性、短期有效，取消后不可再授权。
- 未知服务端异常不得泄露内部细节。
- 所有行为修改必须先有失败测试。

## Review Focus

- 同一 selection 被重复授权时必须拒绝，且不能产生第二次 POST。
- 过期或取消的 selection 必须拒绝授权。
- 用户关闭 Projects 弹窗时，待确认 selection 必须撤销。
- IPC 包装错误不得把 `Error invoking remote method` 展示给用户。
- 包含 Harness service data 的父目录必须返回具体、可操作提示。

---

### Task 1: Electron pending selection lifecycle

**Files:**
- Modify: `desktop/project-control.cjs`
- Modify: `desktop/project-control.test.cjs`
- Modify: `desktop/main.cjs`
- Modify: `desktop/preload.cjs`

**Interfaces:**
- Produces: `chooseProject(): { selection } | { cancelled: true }`、`authorizeProject(token, selectionId)`、`cancelProjectSelection(selectionId)`
- Consumes: Electron `dialog.showOpenDialog` 与现有 native-control request

- [ ] 先添加取消、确认、重复确认、过期 selection 的失败测试。
- [ ] 运行 `node --test project-control.test.cjs`，确认因新接口不存在而失败。
- [ ] 实现最小 pending selection Map、一次性消费、过期清理和新 IPC/preload 方法。
- [ ] 运行 `node --test project-control.test.cjs`，确认通过。
- [ ] 提交 Task 1。

### Task 2: 应用内授权确认与错误整理

**Files:**
- Modify: `desktop/ui/src/app/ProjectsPanel.tsx`
- Modify: `desktop/ui/src/app/ProjectsPanel.test.tsx`
- Modify: `desktop/ui/src/desktop.d.ts`
- Modify: `desktop/ui/src/app/app.css`

**Interfaces:**
- Consumes: Task 1 的 selection/authorize/cancel preload API
- Produces: 应用内确认界面、取消清理、可读错误提示

- [ ] 先添加选择后不立即创建、确认后创建、取消/关闭撤销、IPC 错误清理的失败测试。
- [ ] 运行 `pnpm exec vitest run src/app/ProjectsPanel.test.tsx`，确认预期失败。
- [ ] 实现确认状态、可访问对话内容、busy 控制和错误清理。
- [ ] 运行目标 Vitest、typecheck 与 lint，确认通过。
- [ ] 提交 Task 2。

### Task 3: Project 校验错误映射

**Files:**
- Modify: `src/service/api.py`
- Modify: `tests/integration/test_live_projects.py`

**Interfaces:**
- Consumes: `LocalService.add_project()` 的 `ValueError`
- Produces: 白名单化 `invalid_project` API 错误消息

- [ ] 先添加包含 service data 的父目录返回具体提示、未知错误保持通用提示的失败测试。
- [ ] 运行目标 pytest，确认当前只返回 `Request fields are invalid.`。
- [ ] 在 `/projects` 路由边界实现白名单错误映射。
- [ ] 运行目标 pytest 与相关集成测试，确认通过。
- [ ] 提交 Task 3。

### Task 4: 全量验证与真机流程

**Files:**
- Modify only if a failing verification exposes a covered regression.

**Interfaces:**
- Consumes: Tasks 1-3 的完整流程
- Produces: 构建、自动化测试和 Windows 真机验证证据

- [ ] 运行 desktop Node tests、UI 全量 test/typecheck/lint/build、相关 Python tests。
- [ ] 启动隔离 worktree 的 Harness 桌面端。
- [ ] 真机验证选择目录、应用内取消、应用内授权、具体错误及无原生授权框。
- [ ] 完成整分支代码审查并处理 Critical/Important 问题。
