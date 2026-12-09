# Windows 桌面端发布与模型配置修复设计

## 目标

修复冻结包缺少 `tiktoken` 插件、安装器超时、首次启动被无效默认凭据阻塞，以及模型失败入口错误关闭本地服务的问题。模型设置必须显式支持 DeepSeek，并保证当前 canonical 配置格式与新 Credential Manager 引用在重启和覆盖安装后持续有效。

## 方案

- PyInstaller 显式收集 `tiktoken_ext`，并排除桌面运行时不需要的 LiteLLM proxy/test 内容；打包自检加载 `cl100k_base`。
- 安装冒烟测试等待真实进程退出，Windows 安全扫描的上限放宽到 10 分钟，并输出安装耗时。
- 新配置不再写入 `env:OPENAI_API_KEY`；未显式配置时继续沿用服务已有的环境变量回退逻辑。
- 将 `deepseek` 加入受支持 provider，支持 `deepseek/<model>`、`DEEPSEEK_API_KEY` 和 DeepSeek 兼容 API Base；不放开未经验证的任意 LiteLLM provider。
- 运行失败后的“Open model settings”只打开工作台内的热更新对话框。原生设置入口改称高级项目设置，明确它会重启服务。
- 冻结运行时缺模块导致的 LiteLLM 包装异常归类为 `model_failed`，不误报网络故障。
- 当前尚未发布，不自动导入源码目录或未发布版本的旧配置与旧 keyring 命名。安装版只使用 `%APPDATA%\harness\config.toml` 和当前 `keyring:agent-harness.model/<id>` 引用。
- 当前格式必须覆盖连接测试、保存、重新打开服务和覆盖安装后的连续性；凭据缺失或 Credential Manager 不可用时显示明确的重新填写提示。

## 验证

覆盖 Python 单元测试、React 从失败入口到测试/保存请求的交互测试、DeepSeek API integration、canonical 配置与凭据跨重启测试、覆盖安装配置保留检查、类型检查和打包配置静态测试，并在 Windows 冻结包中执行 tokenizer 自检。
