# 单机 Harness 服务和 CLI

桌面用户可直接按下文的[桌面预览版](#桌面预览版源码启动)启动，在窗口内设置模型凭据。

独立服务和 CLI 需要 Windows、Python 3.11+ 和 uv。在仓库目录运行以下命令。样例配置使用
`openai/gpt-4o-mini`；先确认自己的账户可访问该模型，并在启动服务的同一个终端设置
`OPENAI_API_KEY`。使用其他 LiteLLM 模型时，修改 `harness.toml` 中的 `model`，
并提供相应供应商所需的凭据。

```powershell
uv sync --locked
Copy-Item harness.example.toml harness.toml
```

启动前先检查 `harness.toml` 的 `[[workspaces]]`，确认 `root` 只指向你愿意授权的目录。
然后在同一终端运行：

```powershell
$env:OPENAI_API_KEY = "your-api-key"
uv run --locked harness doctor
uv run --locked harness serve
```

将示例值替换为自己的密钥。`harness.toml` 保存模型、端口、数据路径和可信工作区；
Harness 不会自动读取 `.env` 或 `.env.example`。`doctor` 检查配置格式、现有数据库状态、
产物目录可写性和服务可达性；`model_configured: true` 仅表示配置了模型名称，
不验证 API Key 或模型访问权限。首次启动前显示 `service_reachable: false` 是正常的；
若产物目录尚未创建，`artifact_directory_writable: false` 也可能出现，目录将在 `serve`
启动时创建。

样例配置显式把当前项目目录设为可信工作区：

```toml
[[workspaces]]
workspace_id = "project"
root = "."
```

只配置你愿意让 Agent 读取和修改的项目目录；不要把用户主目录、磁盘根目录或凭据目录
设为工作区。未配置 `[[workspaces]]` 时，本地文件和命令工具不会暴露给模型。

保持 `harness serve` 运行，在第二个终端打开同一仓库目录。按需要选择 Web UI 或 CLI；
`harness chat` 会进入交互模式，使用 `/exit` 返回终端后再运行其他命令。

```powershell
uv run --locked harness web
uv run --locked harness chat
uv run --locked harness --json chat --message "用一句话介绍你自己"
uv run --locked harness session list
uv run --locked harness session resume SESSION_ID
```

`harness web` 要求 `harness serve` 已经在运行；它会通过本机 API 创建一次性 grant，
再在默认浏览器中打开 Web UI。浏览器凭据只保存在当前标签页的 `sessionStorage`，最长有效
12 小时；显式退出、服务重启或凭据到期后，需要重新运行 `harness web`。CLI 不会打印包含
grant 的启动 URL。

CLI 使用 Windows 凭据管理器中同一 profile 的本地 API 令牌。服务仅绑定
`127.0.0.1`。请勿通过反向代理或端口转发公开此服务。配置文件中的相对路径以
配置文件所在目录为基准，默认样例把运行日志、工具记录、会话目录和产物放在
`.harness-local/`。模型可接收提交的文本及该会话的相关历史。

交互中使用 `/exit` 离开。Ctrl+C 停止 CLI 等待，已被服务接受的运行可通过
`session resume` 继续查看。需要停止具体运行时，使用
`harness cancel SESSION_ID RUN_ID SUBMISSION_ID`。待审批操作可在交互中批准或拒绝，
也可调用 `harness approve SESSION_ID RUN_ID SUBMISSION_ID CALL_ID` 或对应的 `deny`。
使用 `--remember session` 只在当前会话记住该调用的精确目标；命令权限绑定完整 argv
的不可逆摘要，而不是整个可执行文件族。使用 `--remember always`
为当前 profile 持久记住。规则从待审批调用派生，CLI 不接受任意路径或命令字符串作为规则。

## 本地工具与权限

每个显式工作区提供六个有界 Native 工具：`file_read`、`directory_list`、
`workspace_search`、`apply_patch`、`git_status` 和 `run_command`。命令工具只接收 argv
数组并直接启动可执行文件，不经过 shell；文件工具拒绝越界路径、敏感目录、符号链接/
reparse point，并遵守 `.gitignore`。`apply_patch` 还要求调用方提供修改前 SHA-256，避免
覆盖并发变化。

权限默认值保持简单且保守：读取操作默认允许，写入和命令操作默认需要审批，未分类操作默认拒绝。
显式 deny 优先于 allow。执行前会重新读取当前规则，因此刚撤销的 allow 或新增
的 deny 会在副作用发生前生效。

```powershell
uv run --locked harness permission list
uv run --locked harness permission revoke RULE_ID
uv run --locked harness audit list
uv run --locked harness approve SESSION_ID RUN_ID SUBMISSION_ID CALL_ID --remember session
uv run --locked harness approve SESSION_ID RUN_ID SUBMISSION_ID CALL_ID --remember always
```

规则和审计命令支持 `--limit` 与 `--before` 分页，输出只包含工作区内相对资源、命令族和
决策结果，不包含补丁正文、完整 argv、环境变量或凭据。撤销只影响后续派发；已经完成的副作用无法撤销。

`harness task list` 显示每个会话最近一次提交的运行，可把返回的 `next_cursor`
传给 `--before` 继续翻页。空会话不产生任务条目，因此一页可以没有条目但仍有下一页。
`harness task show SESSION_ID RUN_ID SUBMISSION_ID` 查看指定运行，`task cancel` 停止它。

使用 `harness session archive SESSION_ID` 收起闲置会话，`harness session list --archived`
查询归档列表，再用 `harness session restore SESSION_ID` 恢复。正在执行或等待审批的
会话须先完成或取消运行。归档保留历史和产物，可随时恢复。

大段结果可以外部化为产物。使用
`harness artifact show ARTIFACT_ID SESSION_ID RUN_ID SUBMISSION_ID` 查看元数据及文本预览，
或用 `harness artifact save ARTIFACT_ID SESSION_ID RUN_ID SUBMISSION_ID DESTINATION`
导出到一个新文件。CLI 在发布导出文件前会校验大小和 SHA-256。

SSE 传递已经落库的状态事件。客户端按事件 ID 续读，并通过 Run API 获取最终状态。
状态日志和通知分别落库。如果服务恰好在两次写入之间崩溃，Run API 仍能返回已提交
的状态，但 SSE 可能少一条通知。
服务重启时，会话重新打开后应用现有运行恢复规则，保留有效的审批请求并安全结束
不可继续的运行。备份前请停止服务并等其退出，然后一起备份三个 SQLite 数据库
及产物目录。诊断命令可检查本地配置、数据目录、SQLite 状态和服务可达性。

当前单机版本包含会话聊天、运行控制、产物读取、持久权限/审计，以及显式工作区内的
文件、搜索、补丁、Git 状态和 Native 命令工具。Web UI 已提供会话列表、对话历史、
消息提交、运行状态、取消及审批操作；产物导出和权限/审计管理仍可使用 CLI。
长期记忆、独立任务队列、删除历史数据及 Web/MCP 工具尚未提供。

## 桌面预览版（源码启动）

桌面模式在 Electron 窗口中打开会话工作台，支持新建和恢复会话、发送消息、查看运行状态、
审批工具调用和取消运行。开发版从源码检出启动。需要 Python 3.11+、uv、Node.js 24
和可运行 Electron 的图形桌面。

```sh
uv sync --locked
npm --prefix desktop ci
npm --prefix desktop exec -- install-electron
uv run --locked harness --config harness.toml desktop
```

Linux 或 macOS 上可用
`cp harness.example.toml harness.toml` 创建配置。桌面命令自己启动服务，关闭窗口即关闭
服务，会话数据按配置保留。若同一配置已有 `harness serve` 进程，请先停止它。桌面模式使用
进程内令牌授权窗口访问本地服务。

### 在桌面配置模型

1. 打开 **Model settings**。首次使用缺少云端凭据时，按钮显示 **Configure model API key**。打开会话后，入口在消息输入框上方。
2. 输入模型名，例如 `openai/gpt-4o-mini` 或账号可访问的 `anthropic/<模型名>`。OpenAI 兼容服务使用 `openai/<服务提供的模型名>`，并填写 API base URL，例如 `http://127.0.0.1:8000/v1`。远程自定义地址使用 HTTPS。无需认证的本地端点可留空 API key。
3. 输入 API key，选择 **Test connection**。这会用当前表单向该模型发送一次简短请求，可能产生供应商费用。测试失败时检查提示，当前配置仍可使用。
4. 选择 **Save settings**，在当前会话中发送一条消息。关闭并重新启动桌面后可继续使用。要更换 Key，在相同供应商和地址下输入新值并保存；要删除，选中 **Remove stored key for this endpoint** 后保存。

桌面首次使用 `harness.toml` 的模型。保存后，桌面使用该 `profile_id` 的模型及地址。Windows 将偏好保存在 `%APPDATA%/agent-harness/`，其他平台使用 `$XDG_CONFIG_HOME/agent-harness/` 或 `~/.config/agent-harness/`。JSON 仅包含模型和地址。删除对应配置文件可恢复项目模型。

密钥按 profile、供应商及端点分别保存在 Windows 凭据管理器、macOS 钥匙串或 Linux Secret Service。测试时新输入的 Key 优先，其次是该端点的已存 Key。供应商默认地址还可回退到 `OPENAI_API_KEY` 或 `ANTHROPIC_API_KEY`；自定义地址单独取 Key。系统凭据库不可用时，解锁它后再保存 Key，或在默认供应商地址使用环境变量。独立 `harness serve` 继续按项目配置和进程环境启动。

桌面运行期间，现有 CLI 管理命令无法连接桌面服务，因为它们读取 Windows 凭据管理器中的
令牌，而桌面服务使用独立的内存令牌。需要导出产物、查看审计或撤销权限时，先关闭桌面窗口，
再在 Windows 上使用同一个配置文件运行以下命令，并在第二个终端执行管理命令。

```powershell
uv run --locked harness --config harness.toml serve
```

切回桌面时先停止独立服务，再运行 `harness desktop`。两种模式使用相同配置中的持久化数据。
关闭窗口会结束当前后端进程，请先处理正在执行的任务。

桌面会话有效期为 12 小时。过期或退出登录后，需要关闭窗口并重新启动桌面以获得新会话。
当前交付为源码启动的预览版；安装包、应用图标启动和窗口内重新授权属于后续工作。
目前已完成 Linux 实际窗口启动和关闭验证，Windows 与 macOS 的真实桌面验证仍待完成。
