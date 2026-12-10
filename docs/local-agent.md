# 单机 Harness 服务和 CLI

桌面用户可直接按下文的[桌面预览版](#桌面预览版)启动，在窗口内设置模型凭据。

独立服务和 CLI 需要 Python 3.11+ 和 uv。在仓库目录运行以下命令。样例配置使用
`openai/gpt-4o-mini`；先确认自己的账户可访问该模型，并在启动服务的同一个终端设置
`OPENAI_API_KEY`。使用其他 LiteLLM 模型时，修改 `[model].name`，并设置对应的
`[model].credential` 引用。

```powershell
uv sync --locked
Copy-Item harness.example.toml harness.toml
```

首次启动不会授权任何文件夹。先为需要的项目显式授权，然后在同一终端运行：

```powershell
$env:OPENAI_API_KEY = "your-api-key"
uv run --locked harness workspace add project C:\path\to\project
uv run --locked harness doctor
uv run --locked harness serve
```

将示例值替换为自己的密钥。`harness.toml` 保存模型、端口和数据路径；
授权工作区保存在 `control.db`，可用 `harness workspace list` 查看、
`harness workspace remove project` 撤销。服务运行期间修改授权后，需要重启服务才能
更新工具目录。
Harness 不会自动读取 `.env` 或 `.env.example`。`doctor` 检查配置格式、现有数据库状态、
产物目录可写性和服务可达性；`model_configured: true` 仅表示配置了模型名称，
不验证 API Key 或模型访问权限。首次启动前显示 `service_reachable: false` 是正常的；
若产物目录尚未创建，`artifact_directory_writable: false` 也可能出现，目录将在 `serve`
启动时创建。

只配置你愿意让 Agent 读取和修改的项目目录；不要把用户主目录、磁盘根目录或凭据目录
设为工作区。未授权工作区时，本地文件和命令工具不会暴露给模型。

`harness config show --origin` 显示生效值与来源，不显示密钥。旧版扁平
`harness.toml` 仍可读取；迁移前先运行 `harness config migrate --dry-run` 检查模型和
工作区来源，再运行 `harness config migrate`。迁移保留原数据库路径，备份旧 TOML 为
`harness.toml.bak`，并把工作区导入 `control.db`。迁移后旧设置不再覆盖新设置。

保持 `harness serve` 运行，在第二个终端打开同一仓库目录使用 CLI；
`harness chat` 会进入交互模式，使用 `/exit` 返回终端后再运行其他命令。

```powershell
uv run --locked harness chat
uv run --locked harness --json chat --message "用一句话介绍你自己"
uv run --locked harness session list
uv run --locked harness session resume SESSION_ID
```

CLI 使用系统凭据库中同一 profile 的本地 API 令牌。服务仅绑定
`127.0.0.1`。请勿通过反向代理或端口转发公开此服务。配置文件中的相对路径以
配置文件所在目录为基准，默认样例把运行日志、工具记录、控制数据和产物放在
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
文件、搜索、补丁、Git 状态和 Native 命令工具。桌面工作台提供会话列表、对话历史、
消息提交、运行状态、取消及审批操作；产物导出和权限/审计管理可使用 CLI。
长期记忆、独立任务队列、删除历史数据及网页读取/搜索工具尚未提供。

### 可选的 Skills、MCP 与 Docker

CLI、桌面工作台和本地 API 共用服务配置与 Agent 组合。编辑 `harness.toml` 的 `[agent]`，按需设置
`skills_root`、`[[agent.mcp_servers]]` 和 `[agent.docker]`；完整示例见
[`harness.example.toml`](../harness.example.toml)。更改后重启本地服务或桌面端。

`skills_root` 指向已有目录，每个直接子目录为一个 Skill，包含 `SKILL.md`。
配置后模型会收到 Skill 目录，并可调用 `load_skill` 激活内容。

MCP 可使用 `stdio`（绝对路径 `command`、可选 `args` 和环境变量映射）或
`http`（HTTPS URL，或本机 HTTP URL）。HTTP 的 `authorization_env` 从服务进程环境
读取 Bearer token。服务启动时连接服务器、发现工具，并将它们作为
`服务器名__工具名` 提供给模型；每次调用经过现有权限审批和审计。服务器不可达或工具
命名冲突会导致启动失败。

Docker 需配置绝对路径 `executable`、带 SHA-256 摘要的 `image`，以及一个已授权
工作区的 `workspace_id`。模型可调用 `docker_run`，传入 `command` 和可选的工作区
相对路径 `cwd`。每次执行先审批；容器禁用网络，并限制 CPU、内存和进程数。不要把
Harness 的配置、数据库或产物目录放进该工作区。桌面端的工作区授权可在项目设置中添加；
独立服务可使用 `harness workspace add`。配置文件不保存 MCP token。
为了防止容器通过文件别名读取工作区外的数据，指向 Harness 配置或数据的硬链接，
以及 Windows reparse point 会被拒绝；服务启动及每次执行前都会检查挂载目录。

## 桌面预览版

Windows x64 可安装版的下载、安装、升级和限制见 [Windows 桌面预览指南](windows-desktop-preview.md)。以下步骤适用于从源码运行桌面版，需要开发工具；安装版无需这些工具，且始终读取 `%APPDATA%\harness\config.toml`。

首次从源码安装需要 Python 3.11+（含 Tk）、uv、Node.js 24 和可运行 Electron 的图形桌面。在仓库根目录运行一次：

```sh
uv sync --locked
npm --prefix desktop ci
npm --prefix desktop exec -- install-electron
```

之后在 Windows 双击 `desktop/Harness.cmd`，也可以为它创建桌面快捷方式。macOS 或 Linux 使用 `desktop/Harness.command`。从终端启动的等效命令是 `uv run --locked harness desktop`。桌面命令会启动本地服务，关闭窗口即关闭服务。

### 配置模型和项目

1. 打开 **Model and project settings**。首次启动缺少默认 OpenAI 模型的凭据时，应用会直接打开设置。填写 LiteLLM 模型名称、供应商 API Key，以及兼容服务需要的 API base URL。自定义地址支持 HTTPS 和本机 HTTP；对无需认证的本机兼容服务，可以填写占位 Key `local`。
2. 点击 **Test connection**，向所选模型发送一条简短消息。这会使用供应商额度。验证成功后点击 **Save** 启动工作台。
3. 在工作台点击 **Projects** 或左栏 **Add project…**，用系统目录选择器选择项目并确认授权。可添加多个目录，项目列表会立即更新，窗口和本地服务不会重启。点击项目旁的 **New conversation** 即可在该目录创建会话。

移除项目时，需要在原生对话框中确认。运行中或等待审批的项目暂不能移除；已有会话保留在 **Unavailable projects**，重新授权同一目录后可继续使用。**Advanced settings** 仍会重启工作台，修改高级配置前请处理运行中的任务和未发送草稿。

桌面启动会读取当前目录已有的 `harness.toml`。如果没有，会使用用户配置目录中的
`harness/config.toml`（Windows 为 `%APPDATA%`，macOS 为 `~/Library/Application Support`，
Linux 为 `$XDG_CONFIG_HOME` 或 `~/.config`）；首次启动会创建该文件，数据默认放在
对应的用户数据目录。工作区初始为空。可用 `harness --config PATH desktop` 显式指定
已有配置文件。

新版配置中，原生设置和工作台内的 **Model settings** 都写入同一个 TOML 模型配置；
密钥只保存在系统凭据库，TOML 只记录引用。工作区授权保存在 `control.db`。
独立的 `harness serve` 读取同一配置。旧版扁平 TOML 保持兼容；在桌面工作台修改项目后，
项目授权以 `control.db` 为准，原生高级设置也会读取和修改这份列表。按上文命令迁移后
启用共享模型设置。桌面外观和面板状态保存在 Electron 的 `ui.json`。

### 使用和恢复

创建会话并输入任务。按 **Enter** 发送，按 **Shift+Enter** 换行；输入法正在组合文字时，Enter 不会发送。切换会话时，工作台会分别保留各会话的未发送草稿。关闭或重新授权窗口会清空内存草稿。已提交的对话历史保存在本地，面板折叠偏好会跨重启保存。

窗口顶部的 **Appearance** 可设置跟随系统、浅色或深色主题，以及蓝、紫、绿、橙四种强调色。桌面选择保存在应用的本地设置文件中，下次打开仍然生效。

对话中会显示运行状态、工具调用及结果。遇到审批时，核对工具名称、工作区和目标，再选择 **Approve** 或 **Deny**。即使折叠 **Run context** 也可以处理审批。模型请求失败时，根据对话中的提示检查设置、测试连接或恢复网络。

桌面会话有效期为 12 小时。到期后，点击 **Reconnect** 并在原生对话框中确认即可重新授权；也可通过 **File → Reconnect…** 主动更换本地窗口会话。这会撤销当前本地服务的窗口令牌，不会删除系统凭据库中的供应商 API Key。关闭桌面窗口会结束本地服务。独立浏览器入口已移除；`harness serve` 只提供本地 API。需要使用独立 CLI 管理命令（例如导出产物或撤销权限）时，先关闭桌面版，然后在 Windows 上使用相同的数据路径启动 `harness serve`。
