# 单机 Harness 服务和 CLI

需要 Windows、Python 3.11+ 和 uv。选择 LiteLLM 支持且自己有访问权限的模型，在
启动服务的终端中配置该供应商所需的环境变量。样例采用 OpenAI 模型，凭据从
`OPENAI_API_KEY` 环境变量读取。

```powershell
uv sync --locked
Copy-Item harness.example.toml harness.toml
uv run --locked harness doctor
uv run --locked harness serve
```

在第二个终端打开同一项目目录。

```powershell
uv run --locked harness chat
uv run --locked harness --json chat --message "用一句话介绍你自己"
uv run --locked harness session list
uv run --locked harness session resume SESSION_ID
```

CLI 使用 Windows 凭据管理器中同一 profile 的本地 API 令牌。服务仅绑定
`127.0.0.1`。请勿通过反向代理或端口转发公开此服务。配置文件中的相对路径以
配置文件所在目录为基准，默认样例把运行日志、工具记录、会话目录和产物放在
`.harness-local/`。模型可接收提交的文本及该会话的相关历史。

交互中使用 `/exit` 离开。Ctrl+C 停止 CLI 等待，已被服务接受的运行可通过
`session resume` 继续查看。需要停止具体运行时，使用
`harness cancel SESSION_ID RUN_ID SUBMISSION_ID`。待审批操作可在交互中批准或拒绝，
也可调用 `harness approve SESSION_ID RUN_ID SUBMISSION_ID CALL_ID` 或对应的 `deny`。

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

首版包含会话聊天、运行控制及产物读取。长期记忆、持久权限规则、独立任务队列、
删除历史数据和 Web UI 尚未提供。
