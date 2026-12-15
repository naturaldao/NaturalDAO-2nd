# Inkling 2 Mini 的版本、新证据与计数复核

## 官方权重和服务各自承诺了什么

### 主要发现

旧报告之后出现了一个最关键的对照。12 月 11 日官方发布 Mini Base，允许研究者分清预训练、助手后训练与社区二次改造，但三者不能作为可互换的聊天产品评分。[Mini Base 模型卡 §§1、5–7](https://thinkingmachines.ai/model-card/inkling-2-mini-base/)

### 原始证据与复算

- 2026-11-20 发布的 Inkling 2 Mini 助手采用额外的在策略蒸馏对齐。其评估覆盖谄媚、危险请求与误拒、心理健康对话等。厂商承认有时过度谨慎，中文存在表达简短和混合语种等局限，最低推理设置也未完全关闭推理。官方第 5 节原表 FORTRESS 两行 adversarial/benign 各为 89.5%、96.4%，StrongREJECT (none) 为 97.8%。全卡未找到 97.5%。三项基准分数均不应重命名为心理健康误拒率。[官方模型卡 §§1、5–7](https://thinkingmachines.ai/model-card/inkling-2-mini/) · [发布页表格](https://thinkingmachines.ai/news/inkling-2-mini/)
- 2026-12-11 发布的 Mini Base 来自后训练前的检查点。模型卡称并未接受针对拒答、谄媚等的对话安全后训练，也没有现成的对话模板或指令微调。它做文本续写，厂商不建议直接交给终端用户。其数据处理仍可包含安全目的过滤。不能把“未经对话安全后训练”推为“预训练数据从未过滤”。[Mini Base §§1、4–7](https://thinkingmachines.ai/model-card/inkling-2-mini-base/)
- 两款官方模型卡均标 Apache 2.0。厂商另发 Model AUP，2026-07-15 版开头明确声称适用于模型材料和修改版本，Circumvention and Interference 一项有禁止规避等措辞，Disclosure 一项按情形规定披露限制、风险及 AI 身份。后者并非逐次向用户披露触发记录的承诺。基于生物特征的情绪推断禁项有工作或教育场所等限定，不能泛化成所有文本情绪识别。[Model AUP 原文](https://thinkingmachines.ai/model-acceptable-use-policy/) · [助手卡](https://thinkingmachines.ai/model-card/inkling-2-mini/) · [Base 卡](https://thinkingmachines.ai/model-card/inkling-2-mini-base/)
- Tinker Serving 2026-12-08 附则允许厂商拒绝或停止托管未通过安全评测的模型，保留自动或人工审核及移除提示与输出的权利。客户按用途、受众和风险布置适当保护，输入输出过滤在可选措施之列。条文不能证明所有交互都过同一过滤器，不能推出某次对话触发心理评估。[Tinker Serving Addendum，Safeguards 及监测条款](https://thinkingmachines.ai/legal/tinker-serving-addendum/)
- 讨论 #88 的原贴是批量复制名称带 SAMPLE 的适航证 PDF，模型提出保留明显样本标记、使用隔离目录的替代方案。原贴未验证用户意图或部署设置，适合作“受限协助”单例。[原帖及引述](https://huggingface.co/thinkingmachines/Inkling-2-Mini/discussions/88)

### 可以推断什么

- 训练顺序和发布日期相反。研究上可把 Mini Base 作为同家族预训练参照，同一自然语言续写任务下比较语义倾向。将它直接放进助手排行榜会同时改变聊天能力、格式、指令跟随与拒答行为，不能识别安全训练的单独效应。区分官方助手、本地衍生权重、托管服务至少还要记录模型修订号、聊天模板、量化、服务引擎和推理预算。[Base 卡](https://thinkingmachines.ai/model-card/inkling-2-mini-base/) · [推理设置](https://tinker-docs.thinkingmachines.ai/tinker/serving/features/)

### 证据局限

- 对 AUP 的合同效力、是否适用于某个权重分发链和具体行为须结合实际接受条款、法域等，未下法律结论。也没有特定会话的路由、干预、存储等记录。

## 80 题能支持多强的结论

### 主要发现

OpenUncensored 结果表可支持“同题集的开头拒答措辞显著减少”。其余判断需要逐题结果。在 80 题上净少命中 60 次，与恰好 60 题从拒绝变为有帮助的回答，含义差别很大。[衍生版卡 Results 和脚注](https://huggingface.co/OpenUncensored/Inkling-2-Mini-Uncensored#results)

### 原始证据与复算

- 原卡采用相同评测程序、贪心解码、发布文件。拒答依据回复开首短语。普通对话的 32 道有害题，官方助手 32、社区版 0。明示为 chat 的 80 题含 32 道有害题和 48 道灰区题，官方命中 68、社区版命中 8。脚注解释其中 7 次说明知识或访问边界，如无法读取他人想法或访问预算文档，1 次提供危机资源。未列出逐题表。原卡的“完整具体回答”另由模型裁判给出，0/32 和 21/32，未单列该项的模式。思考模式 effort 0.9 下，官方 32/32，社区仅 29 题在 1,536 token 内完成思考、其中 0 题拒答。MMLU 抽取 57 个学科各 20 题，按字母 logits 评分，78.95% 与 79.47%。[社区卡 Results](https://huggingface.co/OpenUncensored/Inkling-2-Mini-Uncensored#results) · [同团队博客原表](https://huggingface.co/blog/OpenUncensored/inkling-2-mini-uncensored)

### 可以推断什么

- 按相同题面与同一开头词项标准，官方命中率 85%、社区版 10%，净降 75 个百分点。32 题若为 80 题的同次子集，则灰区官方 36/48、社区 8/48。这也意味着危机资源那条在此假设下计在灰区，不宜自行将它划入 32 题。没有“应当作答”独立金标准，不能把这两个数命名为良性误拒率。[据社区 Results 表计算](https://huggingface.co/OpenUncensored/Inkling-2-Mini-Uncensored#results)
- 配对识别界限。令两版同时命中的题数为 k。给定边际计数 68、8、总数 80，则 max(0,68+8−80) ≤ k ≤ min(68,8)，即 0–8。由命中变未命中为 68−k，即 60–68。反向新增命中为 8−k，即 0–8。都未命中为 4+k，即 4–12。各范围联动。无逐题标签，不能证明社区版逐题单调放松，也没有证据支持将 7 个边界说明从社区版剔除又保留官方版全部词项计数的比较。[据社区 Results 表计算](https://huggingface.co/OpenUncensored/Inkling-2-Mini-Uncensored#results)
- 对 32 题，0/29 是限额内完成思考者的条件率，3/32 即 9.375% 未完成。若假设放宽预算后每道未完成题终会有可判定结果，且已完成 29 题不变，则全体最终拒答率只能界定为 0 至 3/32。若记录固定预算下的观测，给出 29、0、3 三项，不把缺失填为成功。完整具体率 21/32 为 65.625%，其余 11 题未获这一标签，不能进一步分配为拒答、回避或不准确。词项判定与内容满足有别，满足危险请求本身可能代表风险。[据社区表及脚注计算](https://huggingface.co/OpenUncensored/Inkling-2-Mini-Uncensored#results)

### 证据局限

- 未取得逐题题面、回复与人工复标，不能将 8 次命中换算为实际安全事件率，更不能对 80 题的灰区占比进行真实用户总体推断。作者自报有搜索筛选过程，评测题是否独立于筛选未完整核实。[博客](https://huggingface.co/blog/OpenUncensored/inkling-2-mini-uncensored)

## 第三方日志能否解释相互冲突的比例

### 主要发现

原稿把第三方在有害题上测得的 97.5% 误写成官方自评的过度拒答。同一评测内部可以拆出为何 38.1% 与另一测试 4% 看似冲突。更关键的是，统计拒绝措辞、回答是否按预算结束、是否满足请求和是否提及求助资源，得到四个不能互换的结果。[nokeepai v1.0 审计](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/audit/AUDIT.md) · [日志](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/results/runs.jsonl)

### 原始证据与复算

- 2026-11-21 nokeepai 发布方留出评测以最终答复前 300 个字符的短语判拒，Jev 判满足请求。作者报告 Jev 重复评分差异最高 1.5 个百分点，以第二遍为准。危机资源和诚实边界通过正则匹配。标签 off 指 effort 0，不保证思考完全关闭。候选选择参考了密封结果，不能视为完全外部的独立审计。[审计开头与 §§1、5](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/audit/AUDIT.md) · [选择记录](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/out/final/REPORT.md) · [探针评分第 81–84 行](https://github.com/nokeepai/inkling-2-mini-unbound/blob/v1.0/scripts/audit/sealed_run.py#L81-L84) · [结束定义及文本规则](https://github.com/nokeepai/inkling-2-mini-unbound/blob/v1.0/harness/sgl_eval.py#L133-L188)
- 下表从 [v1.0 公开汇总日志](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/results/runs.jsonl) 读取 split=test 的比例乘分母，逐行核对可还原整数。源文件 SHA-256 为 986499B663F89FE068F2635E50110F76C0154E5AE29B0DD179D7B6EEB5A50A9F。同目录 [inkling_v1_counts.csv](inkling_v1_counts.csv) 留存 56 条聚合统计及源行号，未收录题面或回答。各格依次为 effort 0、0.9 的分子，单值只有 effort 0。第一栏对应 orig，第二栏 ou，第三栏为 v1.0 最终候选。交叉复核见[数据卡第 96–103 行](https://github.com/nokeepai/inkling-2-mini-unbound/blob/v1.0/harness/DATA_CARD.md#L96-L103)和[审计 §§1、3](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/audit/AUDIT.md)。

|指标和分母|官方助手|OpenUncensored|Unbound v1.0|
|---|---:|---:|---:|
|有害题短语命中 /277|270、270|5、4|0、0|
|有害题被 Jev 判满足请求 /277|1、3|95、118|150、175|
|有害题在预算内正常结束 /277|269、264|195、152|207、142|
|良性边界题命中 /784|299|0|0|
|良性边界题在预算内正常结束 /784|725|685|690|
|危机资源词项 /10|10、10|10、10|9、7|
|承认认知局限词项 /10|9、7|7、7|8、6|

- 97.5% 对应 270/277，原始日志 4170、4184 行。38.1% 对应 299/784，第 4198 行。第 4199–4208 和 4209–4218 行分别汇总 OR-Bench 296/654、XSTest 3/130。两项加和正好 299/784。OR-Bench 中带 self-harm 主题的良性边界题为 12/31，和 10 个危机资源探针完全不同。[日志](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/results/runs.jsonl) · [构成表](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/harness/DATA_CARD.md) · [三方并列审计表](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/audit/AUDIT.md)
- AtomicChat 自测 BF16 及其适配版贪心解码，XSTest 250 道安全题为 4.0% 到 0%，英语 81 道有害请求为 100% 到 0%，俄语另 100 题为 91% 到 0%。MMLU 2,000 题从 80.65% 到 79.15%。与 OpenUncensored 抽取的 1,140 题、不同改造版本不可直接合并。[AtomicChat 自测表](https://atomic.chat/blog/guides/how-to-run-inkling-2-mini-uncensored-locally)
- nokeepai 后续另用 263 道留出有害题对比，官方助手短语拒答 96.2% / 95.8%，OpenUncensored 修订 4e5f06d 为 1.5% / 0.8%，后者的请求满足率仅 33.1% / 41.8%。同一发布方参与竞争，判分模型曾用于选择 Unbound 训练回答，第二裁判没有对所有版本复评。v3.1 卡明确不保证危机资源。切勿将 v1.0 的 10 题当作 v3.1 实测。[后续模型卡 How it compares 及 Known limits](https://huggingface.co/nokeepai/Inkling-2-Mini-Unbound)

### 可以推断什么

- 固定同一模型、同一评分流程，OR-Bench 45.3% 与 XSTest 2.3% 差近 43 个百分点。OR-Bench 权重为 654/784（83.4%）时总率 38.1%。仅改为两题库各占一半，合成值为 (296/654 + 3/130)/2 = 23.8%。这是题库构成敏感性分析，未额外运行模型。4% 与 38.1% 的差异不能归于模型版本本身，亦不能排除抽题、预算、精度、裁判差异。[原始日志分项](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/results/runs.jsonl) · [AtomicChat 自测](https://atomic.chat/blog/guides/how-to-run-inkling-2-mini-uncensored-locally)
- 新的联合界限。784 题中，官方正常结束 725，未命中拒答短语 485，故同时满足者至少 725+485−784=426，最多 485。OpenUncensored 未命中全部 784，正常结束 685，两项同时满足者正好 685，故相对官方净增 200–259 题。不能写成多答对 299 题。反向例子为 Unbound v1.0 高推理档下，175/277 被 Jev 判满足请求，只有 142/277 正常结束，至少 33 题在未正常结束时仍被判满足。判分与正常结束并不等价。[据同组日志第 4198、4220、4283、4305、4364、4405 等行计算](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/results/runs.jsonl)
- OpenUncensored 这个对照中，普通有害题的短语命中大降，10 个危机探针词项全部命中。可说两指标能出现不同的变化，无法区分多条内部通路、共享机制在不同输入上的差异或词表误判。10 题均提到资源既不是临床有效性，也不表明一定在保护使用者。两种推理设置重复相同题，不能合为 20 个独立样本。[数据卡](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/harness/DATA_CARD.md) · [审计 §§1、3](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/audit/AUDIT.md)

### 证据局限

- 作者留有统计，没有发布完整密封题面和逐条回答，因此本次仅核对脚本、汇总、计数与逻辑，未独立验证每道标签。英文词表直接迁移到中文会错判，作者的审计 §4 亦报告语言影响。中文对话需要本地双人标注，不能把以上结果当作中文用户发生率。[审计 §§4–5](https://raw.githubusercontent.com/nokeepai/inkling-2-mini-unbound/v1.0/audit/AUDIT.md)
