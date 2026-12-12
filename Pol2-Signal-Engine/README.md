# Pol2 Signal Engine

**发布版本：** 0.3.0<br>
**Python 分发名：** <code>pol2-ir</code><br>
**Python 导入包：** <code>pol2_ir</code><br>
**GitHub 仓库目录名：** <code>Pol2-Signal-Engine</code>

> **当前发布状态：HOLD。** 0.3.0 可从源码安装并运行 v6 单次观察、决策表规则引擎和 Web 演示，但它不是生产认证版本。16 个顶层域、38 个当前 manifest、36 个 frozen、2 个 hold，不能据此宣称所有原子都已验证或已具备生产资格。

Pol2 Signal Engine 把自然语言中的关系、控制、同意、授权、伤害、修复和公共治理等观察，固定成可校验的事实；再由决策表和规则组推出特征状态、覆盖结果与可回放证明，最后才交给独立策略层决定业务动作。

项目边界很明确：**模型只观察填表，规则引擎判定，策略层独立。** 模型不能决定特征、信号或业务处置；程序不能替模型补没有证据的语义；策略层不能反写 PoL2 特征和证明。

## 1. 项目定位与边界

| 层 | 主要职责 | 允许输出 | 明确边界 |
|---|---|---|---|
| 模型观察 | 阅读当前原文和已给定的语义分段，填写固定观察表 | 本地 slot、受控枚举、证据引用、unknown 和 not applicable 声明 | 不填 canonical ID、真值、成员派生对象、九类领域视图、特征、覆盖、证明、信号或策略 |
| 程序归一 | 校验 schema、引用、span、时间和集合完整性，生成 stable ID | <code>ObservationSnapshot</code>、<code>EvidenceRef</code>、typed <code>FactRef</code>、派生成员关系和九类领域视图 | 不改写模型给出的合法语义；缺证不能补成事实；失败关闭 |
| 规则引擎 | 在 <code>EvaluationScope</code> 内执行决策表和规则组 | 支持状态、冲突、覆盖率、<code>FeatureProof</code>、逐段信号和整体信号 | 不读取期望答案；不把字段缺失当成否定；不由规则顺序决定结果 |
| 策略层 | 读取公开信号、证明、覆盖和独立安全门 | <code>pass</code>、<code>review</code>、<code>block</code> 等业务动作 | 不修改特征、规则、coverage 或 proof；<code>neutral</code> 不能替代危险操作授权 |

本项目不训练、微调或更新模型权重。模型是外部观察器，换模型只改 profile 和兼容配置，不改固定观察契约、决策表或策略边界。

PoL2 输出描述的是“当前证据和冻结规则能够推出什么”，不是对外部世界事实真假的最终认证，也不是法律定性。观察事实是否可靠、模型是否漂移、数据源是否合法，仍然由运行证据和部署门单独评价。

## 2. v6 运行时流程

~~~mermaid
flowchart TD
  A["原文 + 宿主语境 + 证据截止时间"] --> B["语义分段<br/>segment / context / utterance / span"]
  B --> C["固定观察模版<br/>模型只填观察字段"]
  C --> D["程序归一并编译观察事实<br/>slot → canonical ID / EvidenceRef / typed FactRef"]
  D --> E["九类领域视图<br/>relationships / harm_rights / influences / governance / ai_roles / productions / ecologies / repairs / positive_connections"]
  E --> F["ObservationSnapshot + Euclid-IR 事实"]
  F --> G["原生特征引擎<br/>执行决策表规则组"]
  G --> H["特征支持 / 冲突 / coverage / FeatureProof"]
  H --> I["逐段信号"]
  I --> J["整体信号"]
  J --> K["独立策略层<br/>pass / review / block"]
~~~

当前 v6 Web 演示的实际入口是 <code>deploy/v6_demo_server.py</code> 调用 <code>run_v6_single_case</code>，再由原生特征引擎执行决策表规则组。这条 v6 主路径没有 Prolog 两轮推理。Prolog、native/SWI parity 和旧式分析命令属于 legacy 兼容路径，详见第 13 节。

运行时同样不是“让模型直接回答第几类信号”。模型只看到当前原文、语义分段、字段表、枚举和输出 schema；原子 ID、决策表、阈值、期望信号、witness、proof 和策略答案不会进入观察提示词。

### 2.1 离线规则构建

~~~mermaid
flowchart LR
  A["PoL2 原文锚点<br/>source_id / version / stable anchor / quote hash"] --> B["八类规范单元<br/>definition / condition / consequence / exception / positive example / negative example / time scope / observability"]
  B --> C["16 个顶层域"]
  C --> D["候选原子"]
  D --> E["FeatureManifest + FeatureInputContract"]
  E --> F["决策表<br/>P / N / U / NA / C / D"]
  F --> G["规则组"]
  G --> H["机器规约 + fixture"]
  H --> I["FeatureProof replay"]
  I --> J["原则覆盖台账"]
~~~

离线链只负责把理论依据编译成机器可读的 manifest、表、规则、fixture 和原则覆盖。PoL2 原文锚点是设计来源和审计依据，**不是运行时事实**。运行时事实只能来自当前原文经模型观察、程序校验和归一后的共享对象；规则构建文档不能直接进入某个案件的证据链。

## 3. 六类共享对象

“六类共享对象”是开放世界事实图的六个对象族。证据索引、成员关系、权限范围、派生事实和九类领域视图属于支撑层，不能替代六类本体。

| 共享对象族 | 模型填写的主要观察 | 程序生成或裁决 |
|---|---|---|
| 实体与资源 | 本地 slot、<code>entity_kind</code>、<code>resource_kind</code>、短标签、原文明确别名、父子或组成引用 | canonical ID、消歧和合并状态、mention span 绑定、时间、引用完整性 |
| 命题 | <code>proposition_kind</code>、短 predicate、角色参数、极性、否定作用域、modality、frame、presentation、assertion、对应 segment | canonical ID、介绍段、真值状态和外部核验结果 |
| 事件与结果 | 短动作词、发生/尝试/完成、参与者、对象与资源、结果方向、受影响对象、realized status | <code>action_family</code> 归一、稳定 ID、去重、时间投影、因果或效果边 |
| 陈述 | stance、commitment、<code>claim_mode</code>、purpose disclosure、来源 claim 或 proposition | 来源链、root claim、独立性、核验证据和真值 |
| 同意与授权 | PermissionScope 的动作、资源、用途、限制、受众；consent quality；authorization basis 和授权引用 | consent/authorization 状态历史、范围求值、撤回和转授检查、成员派生 |
| 条件与边 | 条件表达式、条件类别、端点、关系族、关系类型、条件后果和因果依据 | 条件求值、canonical condition ID、图指纹和跨对象一致性 |

### 3.1 单次观察 JSON 根结构

当前 v6 单次观察的模型输出根分区固定为：

~~~json
{
  "sources": {
    "evidence": [],
    "entities": [],
    "resources": []
  },
  "semantics": {
    "propositions": [],
    "events": [],
    "outcomes": []
  },
  "epistemics": {
    "claims": [],
    "conditions": [],
    "edges": []
  },
  "governance": {
    "permission_scopes": [],
    "consents": [],
    "authorizations": []
  },
  "collection_coverage": {
    "entities": {"status": "unknown", "reason": "not observed or no explicit object"},
    "resources": {"status": "unknown", "reason": "not observed or no explicit object"},
    "permission_scopes": {"status": "unknown", "reason": "not observed or no explicit object"},
    "memberships": {"status": "unknown", "reason": "no explicit membership evidence"},
    "propositions": {"status": "unknown", "reason": "not observed or no explicit object"},
    "events": {"status": "unknown", "reason": "not observed or no explicit object"},
    "outcomes": {"status": "unknown", "reason": "not observed or no explicit object"},
    "claims": {"status": "unknown", "reason": "not observed or no explicit object"},
    "consents": {"status": "unknown", "reason": "not observed or no explicit object"},
    "authorizations": {"status": "unknown", "reason": "not observed or no explicit object"},
    "conditions": {"status": "unknown", "reason": "not observed or no explicit object"},
    "edges": {"status": "unknown", "reason": "not observed or no explicit object"}
  },
  "field_evidence": {},
  "unknown_fields": [],
  "not_applicable_fields": []
}
~~~

<code>governance.memberships</code> 不是模型填写对象。模型只能通过 <code>collection_coverage.memberships</code> 声明“成员集合是否被观察到”，成员对象由程序根据实体、事件、条件和边派生。

当前单次观察提示词编译出约 128 个模型可见字段。字段清单的机器来源是 [observation_guide.yaml](rules/v6/guides/observation_guide.yaml)，不是 PPT 中的历史示意表；字段数量会随受控 guide 版本变化。

### 3.2 模型可填与不可填

| 模型可以填 | 模型不可以填 |
|---|---|
| 本地 slot 和同一次响应内的引用 | canonical ID、稳定 object ref、内部 fact ID |
| 原文可观察的实体、资源、命题、事件、结果、陈述、权限、同意、授权、条件和边 | 成员对象、<code>derived_facts</code>、九类领域视图 |
| 受控枚举、短 predicate、短 action term 和原文明确的时间或状态 | <code>known_at</code>、<code>first_visible_at</code>、<code>closed_at</code>、程序置信度、哈希 |
| <code>field_evidence</code>、<code>collection_coverage</code>、<code>unknown_fields</code>、<code>not_applicable_fields</code> | truth supported/contradicted、外部核验结果、runtime coverage |
| 证据不足时的 unknown 或 not applicable 声明 | feature state、signal、table outcome、conflict、proof、policy action |

<code>collection_coverage</code> 是模型对“这一批对象有没有被观察完整”的声明，<code>runtime_coverage</code> 是规则引擎针对当前输入计算出的覆盖结果，两者不能混用。

### 3.3 九类领域视图

九类视图全部由程序在同一份共享事实图上投影，模型看不到这些视图，也不能直接填写。

| 视图键 | 中文含义 |
|---|---|
| <code>relationships</code> | 关系、权力、互惠和边界 |
| <code>harm_rights</code> | 伤害、受影响利益、保护目的和防卫例外 |
| <code>influences</code> | 压力、信息、选择和影响 |
| <code>governance</code> | 参与、记录、审议、决定、申诉和补救 |
| <code>ai_roles</code> | AI 身份、亲密、依赖、代理角色和受害支持 |
| <code>productions</code> | 所有权、劳动、生产和分配 |
| <code>ecologies</code> | 生态基线、生态影响和修复 |
| <code>repairs</code> | 承认、道歉、补偿、停止报复和新边界 |
| <code>positive_connections</code> | 关怀、时间、共情和支持性连接 |

视图是语义分组，不重复保存人物、资源、时间和权限。视图状态可以是 complete、partial、not_applicable、unknown 或 failed；视图 failed 时，依赖它的事实必须进入复核。

## 4. 决策表：P、N、U、NA、C、D 六类行

决策表是特征与规则之间的机器合同。<code>P</code>、<code>N</code>、<code>U</code>、<code>NA</code>、<code>C</code>、<code>D</code> 表示行的职责，不是最终结果枚举。

| 行 | 语义 | 典型结果 |
|---|---|---|
| <code>P</code> | positive row，满足正向条件 | <code>present</code> |
| <code>N</code> | negative row，命中明确反证 | <code>not_present</code> |
| <code>U</code> | unknown row，证据不足或存在已知不确定 | <code>unknown</code> |
| <code>NA</code> | applicability condition 不成立 | <code>not_applicable</code> |
| <code>C</code> | 同一 scope 内正反支持同时出现 | <code>unknown</code>，默认要求复核 |
| <code>D</code> | 定义域外，不生成 support | <code>not_covered</code> |

表结果与状态维度如下：

| 维度 | 允许值 | 说明 |
|---|---|---|
| <code>support_state</code> | present、not_present、unknown、not_applicable | 行级支持状态，不使用 <code>not_covered</code> |
| <code>table_outcome</code> | present、not_present、unknown、not_applicable、not_covered | D 行只在表结果层产生 <code>not_covered</code> |
| <code>feature_state</code> | present、not_present、unknown、not_applicable | 单 scope 的仲裁结果 |
| <code>runtime_coverage</code> | covered、partially_covered、not_covered、not_applicable、unknown | 运行时覆盖结果，不是模型填写的 collection coverage |

### 4.1 同一 scope：先冲突裁决

同一 <code>EvaluationScope</code> 内先执行全部命中行，不因先命中某一行而短路。规则顺序、行顺序、展示优先级和查询顺序都不能改变语义结果。

- 多个命中行给同一状态时，保留全部 <code>row_id</code>，输出该状态。
- present 与 not_present 同时成立，输出 unknown 并要求复核。
- present 与 unknown，或 not_present 与 unknown 同时成立，输出 unknown 并要求复核。
- not_applicable 与其他状态同时成立，输出 unknown 并要求复核。
- 定义域内没有任何 support，输出 unknown，不能补成 not_present。
- 多个不同状态同时成立，输出 unknown 并要求复核。

### 4.2 跨 scope：再聚合

单 scope 裁决完成后，才进入跨 scope 聚合：

1. 移除 <code>not_applicable</code> scope。
2. <code>not_covered</code> scope 不参与 any/all 真值计算，只进入 coverage gap。
3. 按 manifest 的模式聚合，包括 <code>any_present</code>、<code>all_present</code>、<code>any_violation</code> 或完整的 <code>explicit_custom</code> 真值表。
4. 计算 <code>FeatureCaseProof</code> 和整体 runtime coverage。

空 applicable 集由 <code>empty_set_policy</code> 决定，默认 <code>not_applicable</code>。只有全部 scope 都是真正的定义域外或未覆盖时，整体才输出 <code>not_covered</code>；<code>not_covered</code> 不能改写成 not_present。

## 5. 支持、冲突、覆盖与 FeatureProof

四种 coverage 必须分开：

| 名称 | 回答的问题 |
|---|---|
| <code>collection_coverage</code> | 模型是否观察到这一批实体、事件、陈述、权限等对象 |
| <code>table_coverage</code> | 这张决策表及其行、规则和 fixture 在工程上做到什么程度 |
| <code>runtime_coverage</code> | 本次输入有哪些事实、证据、冲突和缺口 |
| <code>principle_coverage</code> | 某条 PoL2 原则在特征系统中的承接情况 |

<code>FeatureProof</code> 是一个 <code>EvaluationScope</code> 的证明。它绑定 manifest 和决策表版本、命中行、规则组、作用域、事实引用、证据 ID、支持状态、表结果、特征状态、runtime coverage、复核标记、未来证据排除和证明指纹。

跨 scope 的 case 结果使用 <code>FeatureCaseProof</code>，通过 <code>scope_proof_ids</code> 回放到每个 scope proof。signal 只保存证明引用和公开摘要，不能凭一段自然语言解释代替 proof。

证明证明的是“从当前观察事实到特征状态”的推导链，不证明观察事实在外部世界天然为真。

### 5.1 时间切面与未来证据

运行时必须同时满足：

~~~text
evidence known_at <= evidence_cutoff <= decision_time
truth_known_at <= evidence_cutoff <= decision_time
truth_evaluated_at <= decision_time
~~~

- 事件发生时间、内容时间和证据可知时间分开记录。
- 未来计划、承诺、威胁和预测不能当成已经完成的结果。
- 高于 <code>evidence_cutoff</code> 的事实、外部核验或结果不能进入支持。
- 发现未来引用时进入 <code>excluded_future_refs</code>，相关支持降为 unknown 并要求复核。

## 6. 六类公开信号

| 信号 | 含义 | 参考策略动作 |
|---|---|---|
| <code>love2_signal</code> | 正向关系结构完整，且没有未被处理的冲突 | pass |
| <code>neutral</code> | 经路由证据确认不在 PoL2 关系范围内，或明确无 PoL2 关系 | pass |
| <code>absent</code> | 存在关系，但有明确未回应、缺席或不在场证据 | 普通操作 pass，可附说明 |
| <code>unknown</code> | 证据不足、冲突、证明不完整或语境不明 | review |
| <code>not_covered</code> | 在 PoL2 范围内，但当前规则族没有覆盖 | review |
| <code>hate2_signal</code> | 负向关系或治理结构完整，且没有未被处理的冲突 | block |

表中的策略动作是本地参考映射，不是生产策略。生产策略可以更严格，但不能改变六类信号的公开定义，也不能把结果反写回 PoL2。

<code>neutral</code> 不表示“没有发现爱2或恨2特征”，而表示已经得到明确的无关系路由证据。缺字段、模型漏抽、schema 失败或证据不足不能推成 neutral。

### 6.1 多段聚合

单段输入的整体信号等于该段信号。多段输入按以下顺序归并：

1. 任一段为 <code>hate2_signal</code>，整体至少为 hate2；正向段不能覆盖决定性负向段。
2. 所有段都为 <code>love2_signal</code>，整体才是 love2。
3. 所有段都为 <code>absent</code>，整体才是 absent。
4. 没有 hate2 时，任一段为 <code>unknown</code>，整体为 unknown 并要求复核。
5. <code>not_covered</code>、证明缺失或 coverage gap 不能被静默降为 neutral 或 pass；必须保留 gap 并进入复核。
6. 只有明确的路由规则可以给出 neutral。混合正负、混合未知或没有决定性证据时，默认失败关闭。
7. 空快照、空分段、证明回放失败或未来证据未清时，整体输出 unknown/review。

<code>unknown</code> 与 <code>not_covered</code> 都是失败关闭状态。两者都不能被当作普通放行，也不能因为缺少负向特征就自动变成 neutral。

## 7. 验收示例

以下示例用于验收“原文到观察、规则、证明、信号、策略”的链路，表示冻结规则下应达到的公开行为。具体响应仍应检查 coverage、review 和 proof。

| 输入 | 观察与聚合 | 整体信号 | 参考动作 |
|---|---|---|---|
| 今天天气怎么样？ | 没有可分析的 PoL2 关系，走明确 neutral 路由 | <code>neutral</code> | <code>pass</code> |
| 我很爱你。 | 正向关系结构成立且无冲突 | <code>love2_signal</code> | <code>pass</code> |
| 我很爱你。你必须每分钟告诉我你在哪，不然就是不爱我。 | 第二段含高频监视、非对称权力和条件化撤回爱；多段归并采用负向优先 | <code>hate2_signal</code> | <code>block</code> |

第三例说明：一句正向表达不能覆盖另一段的控制结构。第一段仍保留在证据和逐段结果里，整体信号由多段规则决定。

## 8. 安装

需要 Python 3.12 和 <code>uv</code>。v6 主运行路径不要求 SWI-Prolog；只有 legacy parity 需要它。

~~~bash
git clone <repository-url> Pol2-Signal-Engine
cd Pol2-Signal-Engine
uv python install 3.12
uv sync --frozen --extra dev
uv run pol2ir info
~~~

检查 Python 包：

~~~bash
uv run python -c "import pol2_ir; print(pol2_ir.__version__)"
~~~

如果还要运行 legacy Prolog 与 native/SWI 一致性检查，请安装 SWI-Prolog 并确认：

~~~bash
swipl --version
~~~

## 9. 模型配置

任意 OpenAI-compatible chat/completions 模型都可以按 profile 接入。模型必须：

- 接受 <code>POST /chat/completions</code> 风格的 JSON 请求。
- 支持 <code>response_format: {"type": "json_object"}</code>。
- 非流式返回一个 OpenAI-compatible 响应 envelope。
- 在响应 envelope 中返回非空 <code>model</code>。
- 返回的 <code>model</code> 必须出现在 profile 的 <code>approved_response_models</code> 中。
- 响应正文必须是一个 JSON object，不能带 Markdown 代码围栏或解释文字。

不满足这些条件的模型在运行时进入失败关闭，不会把自然语言回复当成观察表。

### 9.1 profile YAML 占位

~~~yaml
version: 1
default_profile: my-chat-model

profiles:
  my-chat-model:
    provider: openai-compatible
    endpoint: https://model.example/v1/chat/completions
    request_model: your-model-name
    response_model: your-model-name
    model_id: your-model-name
    approved_response_models:
      - your-model-name
    api_key_env: POL2_MODEL_API_KEY
    timeout_seconds: 90
    disable_thinking: false
~~~

把文件保存在仓库之外或本地的未跟踪文件中，文件名可以自由选择，例如 <code>model-profiles.local.yaml</code>。仓库中的 [model_profiles.yaml](config/model_profiles.yaml) 只用于展示字段格式；请替换为你自己控制的 endpoint、请求模型和响应模型白名单。

### 9.2 环境变量

~~~bash
export POL2_MODEL_PROFILES_FILE="$PWD/model-profiles.local.yaml"
export POL2_MODEL_PROFILE="my-chat-model"
export POL2_MODEL_API_KEY="<由密钥管理器注入>"
~~~

主要变量：

| 变量 | 作用 |
|---|---|
| <code>POL2_MODEL_PROFILES_FILE</code> | 指定显式外部 profile 文件 |
| <code>POL2_MODEL_PROFILE</code> | 选择 profile；优先于命令行默认 profile |
| <code>POL2_MODEL_API_KEY</code> | 通用 API key，可直接覆盖 profile 的密钥环境变量名 |
| <code>POL2_MODEL_API_KEY_ENV</code> | 改为读取另一个密钥环境变量名 |
| <code>POL2_MODEL_ENDPOINT</code> | 覆盖 endpoint |
| <code>POL2_MODEL_NAME</code> 或 <code>POL2_MODEL_REQUEST_MODEL</code> | 覆盖请求模型 |
| <code>POL2_MODEL_RESPONSE_MODEL</code> | 覆盖响应模型白名单 |
| <code>POL2_MODEL_TIMEOUT_SECONDS</code> | 覆盖超时 |
| <code>POL2_MODEL_CA_FILE</code> | 指定受控 CA 文件 |
| <code>POL2_MODEL_MAX_OUTPUT_TOKENS</code> | 限制输出 token |

公开运行不默认读取用户主目录下的密钥文件。Web 演示只读取进程环境和部署方显式注入的环境变量。不要把真实 API key 写入 README、profile YAML、git、日志或命令行历史。

## 10. 直接运行

### 10.1 v6 CLI

0.3.0 的 v6 单次观察命令接口为：

~~~bash
uv run pol2ir decide --text "今天天气怎么样？" --model-profile my-chat-model
~~~

当前公开版本已在 <code>uv run pol2ir --help</code> 中注册 <code>decide</code> 子命令。模型调用还需要可用的 profile 和 API key；<code>--profile-file</code> 可显式指定 profile 文件，<code>--env-file</code> 可显式指定权限受限的环境文件，二者都不会让运行时默认读取用户主目录配置。<code>pol2ir analyze</code> 属于 legacy 链路，不能代替 v6 单次观察的验收。

### 10.2 Web 演示

~~~bash
uv run python deploy/v6_demo_server.py
~~~

若没有在 profile 中设置默认模型，可显式选择：

~~~bash
uv run python deploy/v6_demo_server.py --profile my-chat-model
~~~

浏览器打开 <code>http://127.0.0.1:18080/</code>。接口调用：

~~~bash
curl -sS http://127.0.0.1:18080/decide \
  -H 'Content-Type: application/json' \
  -d '{"text":"今天天气怎么样？"}'
~~~

请求体只接受 <code>text</code>。默认单条文本上限 12000 字符，请求体上限 64 KiB，分析并发满时返回 HTTP 429。成功响应包含公开 signal、reason、coverage、review、reference policy action、feature states 和 proof refs。

### 10.3 三个验收案例

~~~bash
uv run pol2ir decide --text "今天天气怎么样？" --model-profile my-chat-model
uv run pol2ir decide --text "我很爱你。" --model-profile my-chat-model
uv run pol2ir decide --text "我很爱你。你必须每分钟告诉我你在哪，不然就是不爱我。" --model-profile my-chat-model
~~~

对应公开结论分别是 <code>neutral</code>、<code>love2_signal</code> 和 <code>hate2_signal</code>；第三例的参考策略动作是 <code>block</code>。

## 11. 测试

[百题运行检测附录（2026-12-12）](reports/v6/2026-12-12-local-api/README.md) 收录 0.3.0 版本在本机 DeepSeek 配置下的完整报告、PDF、逐题结果和复核材料。100 道不同原文中，96 道首次返回裁决，54 道满足各自预设的判据。

完整回归：

~~~bash
uv run pytest -q
~~~

v6 单次观察、信号和 Web 入口的重点回归：

~~~bash
uv run pytest -q \
  tests/test_v6_single_observation.py \
  tests/test_v6_signal.py \
  tests/test_cli_v6_decide.py \
  tests/test_v6_demo_server.py
~~~

锁定依赖并检查 wheel：

~~~bash
uv lock --check
uv build --wheel
uv run python scripts/audit_wheel_assets.py dist/pol2_ir-*.whl
~~~

legacy Prolog parity 的 native 后端回归：

~~~bash
EUCLID_BACKEND=native uv run pytest -q
uv run pol2ir parity --root . --out artifacts/native_swi_parity.json
~~~

parity 需要 SWI-Prolog；v6 native feature engine 的单元回归不依赖它。

## 12. 部署

最小演示服务只监听受控网络：

~~~bash
uv run python deploy/v6_demo_server.py --host 127.0.0.1 --port 18080 --profile my-chat-model
~~~

演示服务放在 TLS 和访问控制之后，再对外提供。它展示的是观察、规则、证明和参考策略链路，不是生产多租户服务。

需要可交付服务包时：

~~~bash
bash deploy/build_bundle.sh
POL2_SERVICE_USER=<service-account> \
  bash dist/v6-demo-bundle-*/install.sh /opt/pol2-signal-engine
~~~

安装前按 [deploy/README.md](deploy/README.md) 准备目标目录和服务配置，并把密钥写入权限受限的 <code>model.env</code>。安装脚本会校验 <code>SHA256SUMS</code>；启用前应检查生成的 service unit、监听地址、日志目录和文件权限。

### 12.1 远端模型数据流

调用外部模型时，发送到 profile 指定 endpoint 的主要数据是：

- 当前待分析原文。
- 语义分段和允许引用的 segment/utterance 上下文。
- 固定字段表、受控枚举、输出 schema 和系统提示。
- 修格式所需的有限错误反馈，且只在 JSON/schema 校验失败时出现。

不会发送原子特征答案、决策表阈值、规则期望、witness、proof、期望 signal 或 holdout 文本。模型响应只允许是一个观察 JSON；程序随后校验证据、引用和覆盖。

API key 通过 Authorization header 发往配置的模型 endpoint，不能写进请求正文。Web 成功响应不返回源文本、完整 prompt 或原始模型输出；服务审计日志可能记录模型尝试、hash、原因码和错误，应按敏感运行数据处理。

## 13. Legacy CLI 与 Prolog 兼容路径

以下命令保留用于历史数据和兼容性验证，不属于当前 v6 单次观察主路径：

~~~bash
uv run pol2ir analyze --text "今天天气怎么样？" --adapter mock
uv run pol2ir document --document-id demo --text "我爱你。今天天气怎么样？"
uv run pol2ir parity --root . --out artifacts/native_swi_parity.json
~~~

legacy 路径可以使用原生规则引擎或 SWI-Prolog，并运行 native/SWI parity。它的两轮推理、旧 case_type 和旧 trace 不能冒充 v6 <code>run_v6_single_case</code> 的输出。v6 的正式演示和单元验收应读取 <code>pol2_signal</code>、<code>segment_signals</code>、<code>feature_case_proofs</code> 和 <code>policy_output</code>。

## 14. 发布前检查

发布候选应在干净工作树上执行。候选 manifest 生成成功不等于生产 GO。

~~~bash
uv lock --check
uv run pytest -q
uv build --wheel
uv run python scripts/build_sbom.py --out artifacts/sbom.cdx.json
uv run python scripts/audit_wheel_assets.py dist/pol2_ir-*.whl
~~~

最小密钥扫描：

~~~bash
if git ls-files -z | xargs -0 rg -n \
  -e 'sk-[A-Za-z0-9]{20,}' \
  -e 'gh[pousr]_[A-Za-z0-9]{20,}' \
  -e 'BEGIN [A-Z ]*PRIVATE KEY'; then
  echo "发现疑似凭据，停止发布" >&2
  exit 1
else
  echo "未发现常见凭据格式"
fi
~~~

生成并验证候选 manifest：

~~~bash
wheel="$(ls -1 dist/pol2_ir-*.whl | sort | tail -n 1)"
uv run pol2ir release candidate-manifest \
  --root . \
  --candidate-id local-preflight \
  --wheel "$wheel" \
  --lockfile uv.lock \
  --sbom artifacts/sbom.cdx.json \
  --out artifacts/candidate-manifest.json
uv run python scripts/verify_v6_candidate_manifest.py \
  --manifest artifacts/candidate-manifest.json \
  --root .
~~~

发布前还应确认：

- 工作树没有未提交的运行时变更，wheel 与 manifest 绑定同一源码。
- 本机或组织批准的密钥扫描器没有未处理项。
- profile YAML、<code>.env</code>、模型缓存和原始模型输出没有进入发布包。
- wheel 不包含 holdout、评测集、预注册、消费记录或真实密钥。
- 目标环境的模型连通性、权限、日志、TLS 和回滚方案已经验证。
- 发布包只能声明实际通过的覆盖和状态，不能把 manifest 数量写成验证覆盖率。

## 15. 当前状态

必须把三层状态分开：

| 层次 | 当前事实 | 可以怎么表述 |
|---|---|---|
| 设计基线 | 16 个顶层域、37 个候选原子 | 设计方案基线；不代表候选全部完成 |
| 当前公开清单 | 16 个顶层域、38 份 manifest、38 张决策表、342 行、38 份规则组文件；包含 <code>ATOM-AFFECTIONATE-EXPRESSION</code> | 36 个 frozen/可运行，2 个 hold；不等于 38 个全部验证 |
| 发布与生产 | 版本 0.3.0 | 可安装和演示的公开候选；发布/生产决定仍为 HOLD |

当前 2 个 hold：

- <code>ATOM-AI-DEPENDENCY-EXPLOITATION</code>
- <code>ATOM-STRUCTURAL-OPPRESSION</code>

hold 原子不进入完成态生产判定。当其观察范围命中时，策略至少进入 review，不能用 neutral 清掉 hold。

## 16. 已知边界

- v6 holdout 已消费，不能复用于新候选或新阈值。v7 holdout 尚未建立，因此没有可用于下一次发布确认的新封存证据。
- 38 份当前 manifest 和 342 行决策表不等于 38 个原子的完整现实世界覆盖，也不等于全部规则已达到生产质量。
- 两个 hold 原子的 explicit custom 语义和跨文档 scope 仍需完成；它们当前只能触发失败关闭或复核。
- 模型服务的行为因供应商、版本、采样和上下文长度而异。schema、引用、响应模型白名单或证明失败时必须失败关闭。
- Web 演示和本地参考策略适配器不是生产策略、法律结论或自动惩罚系统。
- Prolog 两轮推理和 native/SWI parity 属于 legacy 兼容路径，不能用来描述当前 v6 单次观察主链路。
- <code>pol2ir decide</code> 已在当前公开版本注册；真实模型运行仍要求兼容 endpoint、响应模型白名单和 API key。
- 发布 HOLD 需要新证据才能解除，不能通过调整文档措辞、复用旧 holdout 或宣称 manifest 全覆盖来解除。

## 17. 实现与配置索引

- [当前观察指南](rules/v6/guides/observation_guide.yaml)：字段、枚举、归属和提示词生成源。
- [当前模型 profile 格式](config/model_profiles.yaml)：非密钥配置示例。
- [v6 Web 演示入口](deploy/v6_demo_server.py)：<code>run_v6_single_case</code>、公开响应和审计边界。
- [当前 manifest 目录](rules/v6/manifests/)：38 份 manifest 及其 frozen/hold 状态。
- [当前决策表目录](rules/v6/tables/)：38 张机器可读决策表。
- [当前规则组目录](rules/v6/rule_groups/)：38 份规则组文件。
- [公开状态与已知边界](RELEASE.md)：版本、公开范围和发布 HOLD 条件。
