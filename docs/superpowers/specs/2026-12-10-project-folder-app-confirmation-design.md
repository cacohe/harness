# Project Folder App Confirmation Design

## 目的

新增 Project 时保留 Windows 原生目录选择器，但把选择后的授权确认和错误恢复放回 Harness 应用内，使用户看到一致、明确且可操作的反馈，同时维持 Electron main process 对真实路径的独占控制。

## 目标

- renderer 只能接收不可编辑的展示路径和一次性 selection ID，不能提交任意文件系统路径。
- selection ID 必须短期有效、只能使用一次，并绑定当前 Electron 窗口内的调用流程。
- 应用内确认弹窗说明 Harness 可以读取文件并请求更改；取消不会创建 Project。
- 服务端对已知目录校验失败返回安全、具体的用户提示；未知失败继续使用通用消息。
- 原始 IPC/Electron 错误不直接展示给用户。

## 非目标

- 不替换 Windows 原生目录选择器。
- 不改变 Remove Project 的现有原生确认流程。
- 不允许 Web 版本新增本地 Project。
- 不改变 Project 授权后的工具审批模型。

## 方案

### 已选：main process 持有一次性 selection

`chooseProject()` 只打开系统目录选择器，并返回 `{ selection: { id, root, expiresAt } }`。真实路径保存在 `project-control.cjs` 的内存 Map 中。renderer 展示 `root`，用户确认后调用 `authorizeProject(token, id)`；main process 校验 ID、过期时间及一次性状态，再向 `/v1/projects` 发送真实路径。

### 未选：继续使用 `dialog.showMessageBox()`

安全边界清晰，但系统弹窗与应用视觉、语言和错误恢复割裂，不符合本次体验目标。

### 未选：renderer 直接回传路径

实现简单，但 renderer 可伪造或替换路径，破坏当前 native-control 安全边界。

## 错误与无障碍

- 已知目录错误使用服务端白名单映射，例如包含 Harness service data 时提示选择更具体的项目目录。
- renderer 对 IPC 错误做前缀清理，并保留 main process 返回的安全消息。
- 确认界面使用带名称的 `dialog`、可见路径、`Cancel` 与 `Authorize project` 按钮；打开后焦点进入确认界面，busy 状态禁用重复操作。

