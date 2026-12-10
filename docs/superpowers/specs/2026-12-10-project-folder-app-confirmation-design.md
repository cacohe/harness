# Project Folder App Confirmation Design

## 目的

新增 Project 时保留 Windows 原生目录选择器，但把选择后的授权确认和错误恢复放回 Harness 应用内，使用户看到一致、明确且可操作的反馈，同时维持 Electron main process 对真实路径的独占控制。

## 目标

- workbench renderer 不接收所选路径或授权能力，不能提交任意文件系统路径。
- 授权确认由 Electron main process 创建的隔离模态 `BrowserWindow` 承载，并绑定发起选择的父窗口。
- 应用内确认弹窗说明 Harness 可以读取文件并请求更改；取消不会创建 Project。
- 服务端对已知目录校验失败返回安全、具体的用户提示；未知失败继续使用通用消息。
- 原始 IPC/Electron 错误不直接展示给用户。

## 非目标

- 不替换 Windows 原生目录选择器。
- 不改变 Remove Project 的现有原生确认流程。
- 不允许 Web 版本新增本地 Project。
- 不改变 Project 授权后的工具审批模型。

## 方案

### 已选：main process 持有路径并创建隔离确认窗

`chooseProject(token)` 打开系统目录选择器，真实路径只保留在本次 main-process 调用栈中。选择完成后，main process 创建一个 `sandbox: true`、`contextIsolation: true`、`nodeIntegration: false` 的应用内模态 `BrowserWindow`，展示不可编辑的路径。确认窗没有 preload 或脚本，仅通过 main process 拦截的 `harness-consent:approve` / `harness-consent:cancel` 导航表达选择。只有批准才向 `/v1/projects` 发送真实路径；关闭确认窗、关闭父窗口或两分钟超时均拒绝且不创建 Project。

### 未选：workbench renderer 持有一次性 selection

虽然不直接暴露可修改的真实路径，但同一 renderer 同时持有 selection ID 和授权 IPC；一旦 renderer 被控制，仍可绕过真实用户确认，因此不作为安全边界。

### 未选：继续使用 `dialog.showMessageBox()`

安全边界清晰，但系统弹窗与应用视觉、语言和错误恢复割裂，不符合本次体验目标。

### 未选：renderer 直接回传路径

实现简单，但 renderer 可伪造或替换路径，破坏当前 native-control 安全边界。

## 错误与无障碍

- 已知目录错误使用服务端白名单映射，例如包含 Harness service data 时提示选择更具体的项目目录。
- renderer 对 IPC 错误做前缀清理，并保留 main process 返回的安全消息。
- 隔离确认窗展示可见路径、`Cancel` 与 `Authorize project` 按钮；准确说明 Harness 可以读取该目录，而修改请求仍遵循当前审批规则。

