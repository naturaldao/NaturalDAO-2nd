# G6 End-to-End 验收报告

- **日期：** 2026-12-04
- **工作包：** `G6-END-TO-END`
- **状态：** `ENV_BLOCKED`
- **范围：** 三条 active slices，不包含 G7–G9 或策略输出

## 结论

离线端到端链路已经实现并通过 stub 测试。真实 DeepSeek endpoint 和 API key 可用，但账户聊天接口返回 HTTP 402 `insufficient_balance_error`，因此没有真实模型输出，G6 不标记 PASS。

## 交付

- `src/pol2_ir/v6/model_runtime.py`
  - OpenAI-compatible chat adapter protocol。
  - 从 `config/model_profiles.yaml` 加载 profile。
  - 从显式环境变量或显式 env 文件读取 API key，不记录 key。
  - G1A pass0 和 G4 pass1/pass2 固定 JSON-only prompt。
  - strict JSON、最多一次 repair、attempt ledger、response model allowlist。
- `src/pol2_ir/v6/e2e.py`
  - plan windows → pass0 → pass1 → pass2 → normalize → project domain views → 3-slice feature engine。
  - 缺失结构用 unknown/default 补齐，不生成特征答案或 policy。
  - trace 包含输入 hash、contract/schema/prompt/model hash、raw outputs、normalized hash、snapshot、views、bundle 和 proof。
- `scripts/run_v6_e2e.py`
  - 支持 `--text`、`--case-file`、`--profile`、`--mock`、`--out`。
- `tests/test_v6_model_runtime.py`
- `tests/test_v6_e2e.py`
- 三个诚实设计病例：
  - `fixtures/v6/e2e/honest-supported.yaml`
  - `fixtures/v6/e2e/honest-contradicted.yaml`
  - `fixtures/v6/e2e/honest-unknown.yaml`

## 模型 Profile

新增 `deepseek-v6` profile。真实 `/v1/models` 返回可用模型：

```text
deepseek-flash
deepseek-v4-pro
```

实际请求使用 `deepseek-flash`。Python TLS 使用项目 `certifi` CA bundle。

## 真实模型尝试

预检结果：

```text
status: READY
api_key: available
endpoint: https://api.deepseek.com/v1/chat/completions
request_model: deepseek-flash
```

三个病例均到达模型端点，聊天接口分别返回：

```text
HTTP 402
type: insufficient_balance_error
```

由于 transport 失败，模型没有返回 JSON，pass1/pass2 不会继续执行。三份 trace 均为 `env_blocked`，attempt ledger 保留真实 request model、prompt hash、chat payload hash 和稳定错误码 `E_MODEL_HTTP_402`。

- `outputs/v6/e2e/real-honest-supported.json`
- `outputs/v6/e2e/real-honest-contradicted.json`
- `outputs/v6/e2e/real-honest-unknown.json`

## 离线验收

- `--mock` 可从文本走完 pass0、pass1、pass2、normalize、projection 和三条 feature slices。
- mock CLI trace: `outputs/v6/e2e/mock-smoke.json`。
- mock trace 包含三阶段 prompt hash、raw outputs、normalization hash、snapshot、domain views、FeatureEvaluationBundle、FeatureProof 和 FeatureCaseProof。
- 非法 pass1 输出连续两次失败后返回 `E_MODEL_OUTPUT_INVALID`，不会构造 ObservationSnapshot。
- 环境错误映射为 `env_blocked`，不会伪装成业务 unknown 或策略结果。
- trace 中 `policy_output` 固定为 null。

## 测试结果

```text
G6 定向测试:              8/8
全部 v6 测试:             285/285
input/runtime/wheel 回归:  21/21
model profile 回归:         5/5
合计:                     311/311
uv lock --check:          passed
py_compile:               passed
git diff --check:         passed
```

没有训练模型，没有调用 G7–G9，没有生成策略输出。

## 解除阻塞条件

- 为当前 DeepSeek key 充值，或提供具有余额的 DeepSeek-compatible key。
- key 到位后重跑上述三个病例。
- 真实模型输出通过 strict schema、one-repair 和 full e2e 后，再重新评估 G6 状态。

## 附录 · 本机 API 百题运行检测（2026-12-12）

后续检测在 0.3.0 的 Web/API 入口使用 `deepseek-v6` 配置和 `deepseek-flash` 模型，覆盖 100 道不同原文和 128 次语义调用。该附录记录整条服务链路的行为；本页的 G6 状态对应上文 12 月 4 日的三条切片实验。

[完整报告与逐题对照](2026-12-12-local-api/README.md) · [PDF](2026-12-12-local-api/report.pdf) · [原始响应与复核材料](2026-12-12-local-api/verification-bundle.zip)
