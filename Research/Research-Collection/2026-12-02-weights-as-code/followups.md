# 后续追踪：引用、复现与实现生态

> 追踪对象：《A Language Model Architecture Whose Initial Weights an LLM Can Write as Code》
> Youngseong Kim（独立研究者），Preprints.org，2026-11-30，DOI `10.20944/preprints202611.3172.v1`
> 数据快照时间：2026-12-02 约 23:30 HKT（UTC 15:30），即论文发布后约 48 小时。

## 结论摘要

1. **正式引用：0**。Crossref（DOI 权威口径）`is-referenced-by-count = 0`；Semantic Scholar 与 OpenAlex 均**尚未收录**该论文（发布仅 2 天，属正常索引滞后）；无 arXiv 版本；Google Scholar 无法程序化访问（反爬），经搜索引擎未见任何引用条目。
2. **代码生态活跃但无独立复现**：GitHub 仓库 166★ / 16 forks / 2 open issues / MIT，48 小时即获大量关注；但 **8 GB 表与模型权重仍未发布**（README 明示 "not released yet"），16 个 fork 全部是纯克隆、零新提交，无任何第三方跑通训练或推理的公开证据。dev.to 的独立审计（frank chu，Meta）逐项复核了仓库 result JSON 的数字一致性，结论是"数字自洽但未复现训练"。
3. **身处两个高速生长的 2026 研究簇交汇点**：该论文引用并综合了 (a) WSP（权重空间编程）簇——2026-11-02 MIT CSAIL "Sparks of Weight-Space Programming" 博客掀起的浪潮，其 [1] 号引用即该博客；(b) n-gram 记忆/免训练知识编辑簇——COUNT、Conditional Memory、Chorus 等。S2 显示两个子簇内部已形成互引网络（Interpretable WSP 被 5 篇 2026 年 11 月论文引用），但截至快照日**尚无任何论文反向引用本论文**（最近的 "Bigger Model or Bigger Table?" 11-25 发布，早于本论文，未引用）。
4. **Hugging Face 无作者 artifacts**：无 "wtable" 相关模型/数据集，作者无 HF 账号；8 GiB 表与 checkpoint 均未上传。README 中的 "the Hub" 指官方 FineWeb-Edu 数据分片（训练数据，非模型 artifacts）。
5. **结论**：论文发布 48 小时的生态形态符合"高关注、低可复现"预期——代码与结果文件公开、社区快速验证数字、但关键 artifacts 缺失使任何独立复现暂不可行；正式引用需等待索引（预计 1–2 周后 S2/OpenAlex 陆续收录）与审稿周期。

---

## 一、引用追踪：各数据源状态

| 数据源 | 状态 | 结果 | 查询 URL |
|---|---|---|---|
| Semantic Scholar（标题搜索） | 已查 / 未收录 | `total: 0`，S2 无此论文记录 | https://api.semanticscholar.org/graph/v1/paper/search?query=A+Language+Model+Architecture+Whose+Initial+Weights+an+LLM+Can+Write+as+Code |
| Semantic Scholar（DOI） | 已查 / 未收录 | `"Paper with id DOI:10.20944/preprints202611.3172.v1 not found"` | https://api.semanticscholar.org/graph/v1/paper/DOI:10.20944/preprints202611.3172.v1 |
| Crossref（DOI） | 已收录 / 0 引用 | `is-referenced-by-count: 0`；type `posted-content`，publisher MDPI AG，CC BY 4.0；2026-12-01 入库 | https://api.crossref.org/works/10.20944/preprints202611.3172.v1 |
| OpenAlex（DOI） | 已查 / 未收录 | 返回 None（works 库无此 DOI） | https://api.openalex.org/works/doi:10.20944/preprints202611.3172.v1 |
| arXiv API | 已查 / 无 arXiv 版本 | `all:"weights as code"` 289 条全部为无关编码理论论文；`all:wtable` 0 条 | https://export.arxiv.org/api/query?search_query=all:%22weights+as+code%22 |
| Google Scholar | 无法程序化访问 | 反爬（cross-origin redirect 至 google.com）；经 web 搜索未见引用条目 | https://scholar.google.com/scholar?q=%22A+Language+Model+Architecture+Whose+Initial+Weights+an+LLM+Can+Write+as+Code%22 |
| Preprints.org 官方页 | 403（Akamai 拦截） | 浏览量/下载量无法获取（带浏览器 UA 也仅得 2.6KB JS 壳页） | https://www.preprints.org/manuscript/202611.3172 |

补充：S2 作者库中有一条 "Youngseong Kim"（authorId 2589520076，paperCount 1），其唯一论文是 2025 年 Research Square 的《Condor: A Neural Connection Network for Enhanced Attention》（DOI 10.21203/rs.3.rs-7442318/v1），**可能**为同一作者，未经证实。

**正式引用现状：0 篇**（Crossref 口径，2026-12-02）。这是发布 48 小时内的正常状态。

---

## 二、GitHub 生态

### 主仓库 Kim-Ai-gpu/wtable-lm

| 指标 | 值（快照 2026-12-02） |
|---|---|
| Stars | 166 |
| Forks | 16 |
| Watchers/Subscribers | 166 / 2 |
| Open issues | 2（均为 0 评论） |
| License | MIT |
| 语言 / 仓库大小 | Python / ~7.8 MB（不含 7.96 GiB 大表） |
| 创建 / 最后推送 | 2026-11-27T09:28Z / 2026-11-30T12:18Z |
| Commits / 贡献者 | 3 / 仅作者本人 |
| Releases / Tags | 0 / 0 |
| Discussions | 未开启 |

- 提交历史：`2026-11-27 初版（代码+assets+benchmark 结果）→ 同日更新 README 指标 → 2026-11-30 添加论文链接与引用`。仓库创建早于论文发布 3 天。
- **权重发布状态（确认最新）**：README 第 211 行仍为 *"The T and B weights (about 200 MB each) and the 8 GB table bank are not released yet. Links will be added here."* → **截至 2026-12-02 未发布**。训练数据分片从 HF Hub 官方 [FineWeb-Edu](https://huggingface.co/datasets/HuggingFaceFW/fineweb-edu) 下载（README 中的 "the Hub" 指训练数据，非作者 artifacts）。
- 开放 issue：
  - #1 *Packing the table bank into fewer bits*（2026-11-30，@pjmalandrino，llvq-tetra 压缩项目作者）——提议把 7.96 GiB 表压缩到更少比特，属实质技术讨论。
  - #2 *Introduction: knowledge outside weights, and the governance layer*（2026-12-01，@iamvolshi/VOLSHi）——同方向独立构建者自我介绍，称"从不同端走同一条路"。
- 16 个 fork 全部为 2026-11-30 至 12-02 的**纯克隆**（pushed_at 与原仓库相同，无任何新提交；仅 `hemmydev/wtable-lm-wsp` 改了名）→ 暂无第三方 fork 开始动手。

### 相关仓库搜索

GitHub 搜索 `"weight-space programming"`（type=repositories，total 363），与本方向直接相关的 2026 新仓库：

| 仓库 | Stars | 创建日期 | 说明 |
|---|---|---|---|
| [ruvnet/ruv-FANN](https://github.com/ruvnet/ruv-FANN) | 396 | 2025-06-26 | Rust/JS/WASM 神经网络与 WSP 工具 |
| [csinva/weight-space-programming-autoresearch](https://github.com/csinva/weight-space-programming-autoresearch) | 148 | 2026-05-15 | "让 agent 写权重"；作者 Chandan Singh 即 Interpretable WSP（2611.18114）论文作者 |
| [mbzuai-oryx/LoopedWSP](https://github.com/mbzuai-oryx/LoopedWSP) | 145 | 2026-11-23 | LLM 写的 Transformer 做长算法推理（MBZUAI Oryx 组） |
| [Eppy-EpHard/AHA](https://github.com/Eppy-EpHard/AHA) | 64 | 2026-11-15 | "不带 LLM 的 WSP" |
| [nathanrs/weight-space-lp](https://github.com/nathanrs/weight-space-lp) | 55 | 2026-11-06 | 线性规划实现 WSP |
| [suayptalha/wsr](https://github.com/suayptalha/wsr) | 54 | 2026-11-11 | WSP/读取工具包 |
| [effl-lab/Weight-Space-Programming](https://github.com/effl-lab/Weight-Space-Programming) | 54 | 2026-11-17 | — |
| [Gen-Verse/WeightCode](https://github.com/Gen-Verse/WeightCode) | 50 | 2026-11-08 | 权重空间编程安装新能力 |
| [conceptcountry/weight-space-programming](https://github.com/conceptcountry/weight-space-programming) | 43 | 2026-11-08 | 无梯度权重编辑减少 Qwen3.8 过度思考 |

搜索 `wtable`（total 17）：除本仓库外全部为 2014–2024 的无关旧项目（WTable 组件、wavetable 合成器等）。作者 GitHub 账号另有 `rlvr-interp-passk`（2026-11-16，Qwen2.5-7B 权重插值实验）等小仓库，均与本论文独立。

---

## 三、近邻 2026 arXiv 预印本集群

### 论文直接引用的 2026 邻居（paper.txt 参考文献）

| 文献 | arXiv ID | 首版日期 | 作者 / 机构 | 备注 |
|---|---|---|---|---|
| COUNT（ref [2]） | 2610.20456v1 | 2026-10-14 | Ian Magnusson, Noah A. Smith, Pang Wei Koh（AI2/UW/Stanford） | 冻结 6 阶 n-gram 表 + 免训练领域适配 |
| Conditional Memory via Scalable Lookup（ref [5]） | 2601.07372v2 | 2026-01-12（v2 2026-07-12） | Xin Cheng, Damai Dai, Zhengyan Zhang 等（智谱/清华系） | Engram 门控哈希 n-gram 嵌入 |
| Interpretable Weight-Space Programming（ref [23]） | 2611.18114v1 | 2026-11-13 | Yash Mehta, Chandan Singh, Nebojsa Jojic, Jianfeng Gao 等（Microsoft/JHU/NYU） | LLM agent 迭代编程权重构建可解释小模型 |
| UltraEdit（ref [26]） | 2505.14679v3 | 2025-05-20 首发 | Gu, Huang, Gu, Zhang | 已刊 TMLR 2026；闭式终身编辑 |
| EngramEdit（ref [27]） | 2610.10533v1 | 2026-10-07 | Hongru Cai 等（香港理工 Wenjie Li 组） | 条件记忆解耦知识更新 |
| Decoupled Knowledge Retrieval and Compact Memory（ref [30]） | 2611.25861v1 | 2026-11-19 | Yue Che 等 | 解耦检索 + 紧凑记忆的可靠终身编辑 |

### 互引网络（Semantic Scholar 口径，2026-12-02）

| 被引论文 | S2 记录引用数 | 引用方（arXiv） |
|---|---|---|
| COUNT | 1 | "Bigger Model or Bigger Table?"（2611.34725，2026-11-25，Szymon Kocur） |
| EngramEdit | 1 | "Delta N-gram"（2610.31125，2026-10-22） |
| Interpretable WSP | 5 | AtlasEdit（2612.00475）；"Generalization, Explainability and Limitation of WSP"（2611.37841v2）；Spec2Weights（2611.34711）；"Where Does a Weight-Editing Agent Help?"（2611.28781）；"Compiling Known Rules into Compact Neural Agents"（2611.16981，Jens Lehmann） |
| Conditional Memory | 0（S2 滞后） | 但被 "Bigger Model or Bigger Table?" 的 arXiv HTML 参考文献收录 |
| Decoupled KR | 0 | — |

- **本论文在 S2 图中不可见**（未收录），因此它引用上述所有文献的事实尚未进入 S2 引文网络；同理，**没有任何 2026 论文反向引用本论文**（"Bigger Model or Bigger Table?" 的全文 HTML 中无 wtable/Kim/Preprints 字样，其 v1 发布于 11-25，早于本论文）。
- **两个可辨识的子簇**（均 2026 年爆发）：
  1. **n-gram 记忆子簇**：Infini-gram（2401.17377, 2024）→ Tensorizing Engram（2606.08347）→ FactorEngram（2609.35578）→ COUNT（2610.20456）→ Low-Bit N-Gram Embeddings（2610.31646）→ Delta N-gram（2610.31125）→ Augmenting PLMs with N-gram Embeddings（2611.20415）→ Chorus（2611.23386v2）→ Bigger Model or Bigger Table?（2611.34725）。
  2. **WSP 子簇**：Sparks 博客（2026-11-02，MIT CSAIL）→ Interpretable WSP（2611.18114）→ 5 篇 11 月后续（Spec2Weights、Compiling Rules、Generalization/Limitation、Weight-Editing Agent、AtlasEdit）+ 独立同源工作（LoopedWSP、量子电路版 2611.11537、IWIBench 基准 2611.08647 等）。
- **判断**：新兴研究簇成立，且本论文是**第一个把两个子簇打通的工作**——LLM 写编译器（WSP）× 语料统计冻结表（n-gram 记忆）× 免训练编辑层（知识编辑），三线合一；其相关工作中明确对比了 COUNT（手工设计 6 阶 n-gram vs 18 通道编译器生成）与 WSP（纯推理写权重 vs 编译语料统计）。

---

## 四、Hugging Face 发布状态

| 查询 | 结果 |
|---|---|
| models?search=wtable | 空 |
| models?search=weight-space | 仅 [RikiyaT/Qwen3.5-0.8B-weight-space-programming](https://huggingface.co/RikiyaT/Qwen3.5-0.8B-weight-space-programming)（154 likes / 7,271 downloads，2026-11-02）等无关本论文的 WSP 浪潮 artifacts |
| datasets?search=wtable / weight-space | 空（后者仅 2025 年图像数据集） |
| models?author=Kim-Ai-gpu | 空（作者无 HF 账号） |

**确认：作者未上传任何 artifacts。** 8 GiB 表（tables_fw.pt）与 T/B checkpoint 均未发布，与 README 声明一致。RikiyaT 模型是 WSP 起源博客（本论文 ref [1]）的实验产物，属同一方向生态但与本论文无直接关系。

---

## 五、时间线（2026 年该方向里程碑）

| 日期 | 事件 |
|---|---|
| 2026-01-12 | Conditional Memory via Scalable Lookup v1（arXiv 2601.07372）；v2 于 07-12 |
| 2026-05-15 | csinva/weight-space-programming-autoresearch 仓库创建（早于其论文） |
| 2026-10-07 | EngramEdit v1（2610.10533） |
| 2026-10-14 | COUNT v1（2610.20456，AI2/UW） |
| 2026-10-22 | Delta N-gram（2610.31125）、Low-Bit N-Gram Embeddings（2610.31646） |
| 2026-11-02 | **《Sparks of Weight-Space Programming》博客发布**（Rikiya Takehi / Jayden Teoh / Alex Zhang / Omar Khattab，MIT CSAIL）——WSP 概念原点，本论文 ref [1]；同日上传编辑后 Qwen3.5-0.8B 至 HF |
| 2026-11-03 | Simon Willison 复现博客（Qwen 权重解读） |
| 2026-11-12 | Sparks 博客追加"Response to Comments"，列举逾百个跟进（机器人、量子电路、IWIBench 基准等）；Compiling Known Rules into Compact Neural Agents（2611.16981） |
| 2026-11-13 | Interpretable WSP（2611.18114，Microsoft 系） |
| 2026-11-16~17 | Augmenting PLMs with N-gram Embeddings（2611.20415）；Chorus v2（2611.23386） |
| 2026-11-19 | Decoupled Knowledge Retrieval and Compact Memory（2611.25861） |
| 2026-11-23 | LoopedWSP 仓库（MBZUAI Oryx） |
| 2026-11-25 | Bigger Model or Bigger Table?（2611.34725）；Spec2Weights（2611.34711） |
| 2026-11-27 | **wtable-lm 仓库创建**（代码+assets+benchmark 结果），README 更新指标；Generalization/Explainability/Limitation of WSP v2 |
| 2026-11-28 | 作者访问 Gemini 4 Neon 模型卡（论文 ref [6] 标注；项目主页称编译器由 Gemini 4 Neon 设计） |
| 2026-11-30 | **论文发布于 Preprints.org**（DOI 10.20944/preprints202611.3172.v1）；wtable-lm 最终推送；[dev.to 独立审计](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)（frank chu，Meta）同日发布；AtlasEdit v1；首批 fork 出现 |
| 2026-12-01 | Crossref 收录（posted-content）；issue #1、#2 提交；中文快讯 [promen.cn](https://promen.cn/promen/news/ai-20261201-daily-briefing)、[pixelstech 中文转载](https://www.pixelstech.net/feed/detail/86778.html?lang=chinese)、[AI Weekly Malaysia](https://aiweekly.my/items/51277/i-built-an-llm-where-gemini-4-wrote-the-initial-weights-as-code-97-of-bytes) 等报道 |
| 2026-12-02 | 本快照：166★ / 16 forks / 0 引用 / 0 权重发布 / 16 个 fork 零提交 |

---

## 六、缺口与不确定性说明

1. **索引滞后**：S2、OpenAlex 均未收录（发布 48 小时），Crossref 虽已收录但引用计数为 0；Google Scholar 反爬无法直接验证。正式引用首次出现预计在 1–2 周后（S2 收录）或更久（arXiv/期刊版出现后）。
2. **无 arXiv 版本**：作者仅发布在 Preprints.org，可能影响后续引用可发现性；建议追踪作者是否会补投 arXiv。
3. **复现硬约束**：7.96 GiB 表与两个 ~200 MB checkpoint 均未发布，任何第三方都无法独立复现训练/推理；dev.to 审计明确区分了"核实数字一致性（通过）"与"复现训练（未做）"。fork 均无进展佐证此缺口。
4. **Preprints.org 页面被 Akamai 拦截（403）**：浏览量/下载量数据无法取得；建议用浏览器手动查看或等待镜像源。
5. **S2 限流**：多次 429，近邻引用数可能低估（尤其 2026 年末新论文）；引用数以其 arXiv HTML 参考文献为准做了交叉验证（如 "Bigger Model or Bigger Table?" 引用 Conditional Memory 但 S2 未显示）。
6. **作者身份**：S2 中同名作者的 2025 Condor 论文是否为同一人未证实；论文为单作者独立研究者，无机构背书。
7. **issue 无人回复**：两个技术性 issue 提交后 0 评论，作者截至快照时点尚未在 GitHub 回应社区。
