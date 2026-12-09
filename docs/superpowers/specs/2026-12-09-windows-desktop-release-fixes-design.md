# Windows 桌面端发布与模型配置修复设计

## 目标

修复冻结包缺少 `tiktoken` 插件、安装器超时、首次启动被无效默认凭据阻塞，以及模型失败入口错误关闭本地服务的问题。

## 方案

- PyInstaller 显式收集 `tiktoken_ext`，并排除桌面运行时不需要的 LiteLLM proxy/test 内容；打包自检加载 `cl100k_base`。
- 安装冒烟测试等待真实进程退出，Windows 安全扫描的上限放宽到 10 分钟，并输出安装耗时。
- 新配置不再写入 `env:OPENAI_API_KEY`；未显式配置时继续沿用服务已有的环境变量回退逻辑。
- 运行失败后的“Open model settings”只打开工作台内的热更新对话框。原生设置入口改称高级项目设置，明确它会重启服务。
- 冻结运行时缺模块导致的 LiteLLM 包装异常归类为 `model_failed`，不误报网络故障。

## 验证

覆盖 Python 单元测试、React 交互测试、类型检查、打包配置静态测试，并在 Windows 冻结包中执行 tokenizer 自检。
