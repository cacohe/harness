# DeepSeek 与当前配置连续性实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让应用内模型设置完整支持 DeepSeek，并证明当前 canonical 配置与新 Credential Manager 引用在服务重启和覆盖安装后持续有效。

**Architecture:** 在现有显式 provider allowlist 中加入 `deepseek`，继续复用 `Endpoint`、`CanonicalModelSettings` 和 LiteLLM gateway，不开放任意 provider。配置连续性只覆盖当前 `%APPDATA%\harness\config.toml` 与 `keyring:agent-harness.model/<id>` 格式；不导入源码目录或未发布旧版本格式。

**Tech Stack:** Python 3.11、FastAPI、LiteLLM、keyring、pytest、React 19、Vitest、GitHub Actions PowerShell

**Spec:** `docs/superpowers/specs/2026-12-09-windows-desktop-release-fixes-design.md`

## Global Constraints

- 只显式增加 `deepseek`，不接受任意 LiteLLM provider。
- DeepSeek 默认环境变量为 `DEEPSEEK_API_KEY`，默认 API Base 为 `https://api.deepseek.com`。
- 不自动导入源码目录或未发布版本的配置与 keyring 命名。
- API Key 不得写入 TOML、HTTP 响应、日志或测试输出。
- 继续使用当前 canonical 配置与 `keyring:agent-harness.model/<id>` 引用。

## Review Focus

- `deepseek/deepseek-chat` 带显式 HTTPS API Base 时应通过解析并进入连接测试。
- DeepSeek 未填写 API Base 时应使用 `DEEPSEEK_API_KEY` 与默认 endpoint。
- 从模型失败按钮打开的同一对话框必须能够发出测试和保存请求。
- 保存后的 canonical 配置重新创建服务对象时必须读取同一 keyring 凭据。
- 覆盖安装不得覆盖 `%APPDATA%\harness\config.toml`。

---

### Task 1: DeepSeek provider 与 API 设置链路

**Files:**
- Modify: `src/service/model_settings.py`
- Test: `tests/integration/test_desktop_model_settings.py`
- Test: `tests/unit/service/test_canonical_model_settings.py`

**Interfaces:**
- Produces: `Endpoint.parse("deepseek/<model>", api_base)` 和 `_DEFAULTS["deepseek"]`。

- [x] **Step 1: 写失败测试**：断言 DeepSeek 模型、显式 Base、`DEEPSEEK_API_KEY` fallback 以及连接测试/保存 API 均可用。
- [x] **Step 2: 验证 RED**：运行 `pytest tests/integration/test_desktop_model_settings.py tests/unit/service/test_canonical_model_settings.py -q`，确认失败来自 DeepSeek 被 `Endpoint.parse()` 拒绝。
- [x] **Step 3: 最小实现**：在 provider allowlist 和 `_DEFAULTS` 中加入 DeepSeek，保持 URL 安全校验不变。
- [x] **Step 4: 验证 GREEN**：重跑上述测试并确认通过。

### Task 2: 从模型失败入口到测试和保存的 UI 回归

**Files:**
- Modify: `desktop/ui/src/app/ModelSettings.test.tsx`
- Modify: `desktop/ui/src/workbench/RunFeedback.test.tsx`
- Modify if required: `desktop/ui/src/workbench/Workbench.tsx`
- Modify if required: `desktop/ui/src/app/ModelSettings.tsx`

**Interfaces:**
- Consumes: `ModelSettings.openRequest` 与 `RunFeedback.onOpenModelSettings`。
- Produces: 可验证的失败入口 → 对话框 → `POST /v1/model-settings/test` → `PUT /v1/model-settings` 流程。

- [x] **Step 1: 写失败测试**：以 `deepseek/deepseek-chat` 打开失败恢复入口，填写 key，依次测试和保存，并断言请求 body 与顺序。
- [x] **Step 2: 验证现状**：运行 `vitest` 定向测试；现有 wiring 已满足完整入口和请求链路，因此该测试作为 characterization coverage 直接通过。
- [x] **Step 3: 最小实现**：仅修正测试暴露的 wiring 问题；如果现有 wiring 已满足，则不改生产组件。
- [x] **Step 4: 验证 GREEN**：运行完整 UI 测试、typecheck、lint 和 production build。

### Task 3: 当前配置、凭据与覆盖安装连续性

**Files:**
- Modify: `tests/unit/service/test_canonical_model_settings.py`
- Modify: `tests/unit/desktop/test_packaged_main.py`
- Modify: `.github/workflows/windows-desktop.yml`
- Modify: `docs/windows-desktop-preview.md`

**Interfaces:**
- Consumes: `CanonicalModelSettings.save()`、`CanonicalModelSettings.active_preferences()` 和安装版固定配置路径。
- Produces: 当前格式跨服务重启与覆盖安装保留的自动化证据。

- [x] **Step 1: 写失败测试**：保存 DeepSeek key 后重新创建 `CanonicalModelSettings`，断言 model、Base、keyring 引用和 key 均恢复；缺失 key 时断言明确重新认证提示。
- [x] **Step 2: 验证现状与 RED**：canonical 连续性测试作为既有行为的 characterization coverage 直接通过；DeepSeek 缺失 key 提示测试先失败，再由最小 provider 映射修复。
- [x] **Step 3: 增加覆盖安装检查**：Windows workflow 在静默安装前写入当前格式 sentinel 配置，并在安装后比较 SHA-256，证明安装器不覆盖已有用户配置。
- [x] **Step 4: 更新文档**：明确只支持当前 canonical 格式，不自动导入源码目录或未发布旧格式。
- [x] **Step 5: 验证 GREEN**：运行相关 Python 测试、Ruff、workflow 静态测试和 `git diff --check`。

### Task 4: PR 更新与评审回复

**Files:**
- Modify: PR #43 body

**Interfaces:**
- Consumes: Tasks 1–3 的验证结果。

- [ ] **Step 1: 更新 PR 验证说明和兼容范围**，保留 #40/#41 的准确关闭条件。
- [ ] **Step 2: 在两个 inline review thread 分别回复实现与范围依据。**
- [ ] **Step 3: 提交、推送并等待全部 CI 通过。**
