# Optional Agent Capabilities Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 CLI、桌面工作台和本地 API 通过统一服务配置调用 Skills、MCP 和 Docker。

**Architecture:** 在新版 TOML 配置中声明可选能力，由 `create_local_service` 统一组装。MCP 通过官方 SDK 连接，已有 gateway 负责发现后的执行；Docker 使用现有 gateway，所有新增工具同时进入模型请求、路由和持久权限策略。

**Tech Stack:** Python 3.11+、FastAPI、LiteLLM、MCP Python SDK、Docker CLI、pytest。

**Spec:** `docs/superpowers/specs/2026-12-08-optional-agent-capabilities-design.md`

## Global Constraints

- 默认无可选能力；配置显式启用，启动失败时不得留下 MCP 连接。
- Skills 仅加载 `FilesystemSkillProvider` 的 catalog，用户仍通过 `load_skill` 激活。
- MCP 支持本地 stdio 与 Streamable HTTP；密钥仅通过环境变量引用传入。
- Docker 仅使用摘要固定镜像和显式授权工作区；所有 MCP/Docker 调用先审批。
- 现有核心协议不因入口而分叉，旧版扁平配置保持原行为。

## Review Focus

- MCP 返回的分页工具目录异常或重复时，服务应失败并关闭连接。
- MCP/Docker 的参数或工具名碰撞时，模型不得拿到有歧义的目录。
- Docker 工作区包含配置或数据目录时，服务应拒绝挂载。
- 已批准的 MCP/Docker 调用被新增 deny 规则覆盖时，不得派发。
- MCP 环境变量缺失时，不得悄悄启动无认证服务器。

---

### Task 1: 配置契约

**Files:** `src/service/config.py`、`src/service/capability_config.py`、`src/cli/main.py`、`harness.example.toml`、`tests/unit/service/test_capability_config.py`

**Interfaces:** 输出 `LocalServiceConfig.skill_root: Path | None`、`mcp_servers: tuple[MCPServerConfig, ...]` 和 `docker: DockerConfig | None`；供任务 3 使用。

- [ ] 先写有效配置、默认关闭、无效路径/URL/重复名称、Docker 工作区校验的测试，并确认失败。
- [ ] 实现严格 TOML 解析、不可变配置值和 `config show` 的脱敏展示，使测试通过。
- [ ] 运行配置相关测试、ruff 与 mypy，提交。

### Task 2: MCP 传输客户端

**Files:** `src/adapters/tools/mcp_client.py`、`pyproject.toml`、`uv.lock`、`tests/unit/adapters/tools/test_mcp_client.py`

**Interfaces:** 输出 `mcp_client_factory(source: MCPServerConfig) -> object`，返回支持 `list_tools`、`call_tool`、`aclose` 的异步上下文管理器；任务 3 注入现有 `MCPToolGateway`。

- [ ] 先写 stdio/HTTP 连接、分页目录、参数派发、变量缺失和关闭行为的边界测试，并确认失败。
- [ ] 加入官方 MCP SDK，封装客户端，兼容现有 gateway 的描述符与结果契约，使测试通过。
- [ ] 运行客户端测试、ruff 与 mypy，提交。

### Task 3: 服务组合与权限

**Files:** `src/service/capability_composition.py`、`src/service/composition.py`、`src/service/permissions.py`、`tests/integration/test_optional_capabilities.py`、`tests/unit/service/test_permissions.py`

**Interfaces:** 输出服务启动时固定的新增 `ToolSpec` 与路由；生产组合继续添加保留的 `read_artifact` 和 `load_skill`。

- [ ] 先写模型可见 Skills/MCP/Docker、默认不变、审批派发、碰撞拒绝、连接回收和 deny 再校验测试，并确认失败。
- [ ] 组装三个能力并合并目录、执行网关与权限分类；处理关闭和失败路径，使测试通过。
- [ ] 运行服务与权限测试、ruff 与 mypy，提交。

### Task 4: 服务入口与文档验收

**Files:** `docs/local-agent.md`、`README.zh-CN.md`、`harness.example.toml`、`tests/integration/test_shared_config_entrypoints.py`

**Interfaces:** 独立服务和桌面模式加载同一 TOML 与已授权工作区；CLI 使用本地 API，不增设能力管理 UI。

- [ ] 先扩展入口测试，验证独立服务与桌面模式读取同一能力配置，并确认失败。
- [ ] 补充用户配置样例与操作文档，使测试通过。
- [ ] 运行完整 Python 测试、mypy、ruff、桌面 UI 检查，提交并复核 diff。
