# 可选 Agent 能力接入设计

## 目标

用户通过同一份本地配置显式启用 Skills、MCP 和 Docker。`harness serve`、CLI 和 `harness desktop` 使用同一个 `create_local_service`，因此相同配置与工作区授权产生相同的模型可见能力。独立浏览器入口已移除。缺省配置不启动这些适配器。

## 方案

比较过三种方案：各入口分别组装能力会导致工具目录与权限漂移；只注入执行网关会让模型看不到工具；在服务组合根同时注入 `ToolSpec`、执行网关和权限策略，最符合现有架构。采用第三种。用户选择统一配置并可调用，不增加三套能力管理界面。

## 配置

- 新版 TOML 的 `[agent]` 可设置 `skills_root`，指向已有、受信任的 Skill 容器；缺省关闭。运行时由现有 `FilesystemSkillProvider` 提供 catalog 与 `load_skill`。
- `[[agent.mcp_servers]]` 显式声明唯一名称和 `stdio` 或 `http` 传输。stdio 使用绝对命令路径、参数与可选的环境变量引用；HTTP 使用 HTTPS 或本机 HTTP URL，认证令牌只从环境变量读取。启动时发现工具，固定当次服务的模型可见目录；重启服务重新发现。
- `[agent.docker]` 显式声明已授权的 `workspace_id`、绝对 Docker CLI 路径和摘要固定的镜像。服务暴露一个 `docker_run` 工具，接受有界 `command` 和工作目录，执行器沿用现有的资源、网络和清理限制。Docker 工作区不能包含 Harness 数据库、Artifact 或配置文件。
- 旧版扁平配置保持原行为。`config show` 展示非密钥的能力来源与摘要；新增能力需要重启服务。无效配置、重复工具名或不可用的显式 MCP 服务在启动时失败。

## 权限与生命周期

MCP 和 Docker 工具都需要审批；用户可针对精确参数记住许可。审计只记录名称、工作区和参数摘要。工具在派发前再次校验权限，MCP 和 Docker 网关沿用 durable execution claim；MCP 连接由服务持有并在关闭或组合失败时回收。Skills 不自动激活。

## 验收

配置解析拒绝无效路径、URL、重复名称和不安全工作区。集成测试验证独立服务和桌面模式使用同一组合根，CLI 经由本地 API 调用；模型能看到新增工具、审批后能够派发、默认目录不变、失败时释放 MCP 连接。真实 MCP stdio/HTTP 客户端和 Docker 工具目录分别有边界测试。运行完整 Python 检查与桌面 UI 检查。
