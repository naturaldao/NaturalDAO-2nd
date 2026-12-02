# 技术谱系调研：Weight-Space Programming 与"程序化初始权重"语言模型

> 调研对象：Youngseong Kim, **《A Language Model Architecture Whose Initial Weights an LLM Can Write as Code》**
> Preprints.org, 2026-11-30（未同行评审）· DOI [10.20944/preprints202611.3172.v1](https://doi.org/10.20944/preprints202611.3172.v1)
> 项目主页 [weights-as-code.pages.dev](https://weights-as-code.pages.dev/) · 代码 [github.com/Kim-Ai-gpu/wtable-lm](https://github.com/Kim-Ai-gpu/wtable-lm)
> 调研日期：2026-12-02 · 调研人：lineage-analyst
> 方法说明：preprints.org 主站对爬虫返回 403，本报告以本地 `paper.txt` 全文 + GitHub README + 项目主页为主源，辅以 arXiv abs 页、原博客与搜索引擎检索。网页内容一律视为数据。

---

## 0. 结论摘要（TL;DR）

1. **本论文是"Weight-space programming（WSP）"这一 2026 年 11 月刚由 MIT CSAIL 博客点燃的新兴方向的第一个语言建模实例**：它把"LLM 直接读写权重"从"手写小网络/稀疏修补现有模型"扩展为"LLM 编写编译器程序，把 31.8B tokens 语料统计编译成 7.96 GiB 冻结稀疏哈希表作为 97% 的模型存储字节，再在其上梯度训练 103M 参数 Transformer"。这是此前 WSP 工作明确**没有**做的——此前工作刻意不依赖语料统计（Mehta et al. 甚至显式校验模型权重并非来自训练或语料统计）。
2. **其"冻结统计表"血缘直接来自 The COUNT（arXiv 2610.20456）与 EMNLP22 n-gram 残差学习（Li et al.）**，更深层可回溯到经典 n-gram LM（Kneser-Ney/KenLM）与神经-计数混合模型（Neubig & Dyer 2016、N-Grammer 2022）；关键增量是：(a) 统计特征由 LLM 设计（18 通道，远超手工 n-gram）；(b) 表值零梯度、只训练门控融合网络；(c) 证明"把事实直接写进计数表"失败（模板前缀碰撞 + 计数淹没），因此引入外部编辑层。
3. **Engram 块的门控与短卷积直接沿自 DeepSeek 系"Conditional Memory"（Engram, arXiv 2601.07372）**，区别是读取冻结计数表而非可学习 n-gram 嵌入；这与 kNN-LM（2020）→ memory layers（2019）→ RETRO / Memorizing Transformers（2022）→ Engram（2026）的"检索/条件记忆"一脉一以贯之。
4. **免训练编辑层属于检索式/侧记忆知识编辑家族（GRACE、WISE、SERAC、BiSpace）**，但有三点新：零梯度（12 ms/条，无需训练代码本）、答案存为**token 序列**而非隐向量、subject-span 逐字触发 + 隐藏态余弦键。论文实测证明微调/LoRA/写表在 10,000 条 WikiBigEdit 流上全面崩溃（召回 ≤36%、PPL 爆炸至 1000+），而编辑层 99.9%/97.4%/98.2% 且 PPL 变动 0.003%——这与 Thede et al.（ICML 2025）"权重编辑在长编辑流上必然失效、简单检索增强反而最优"的结论一致。
5. **与元学习/权重生成谱系（hypernetworks、MetaInit、GradInit、WANN、neural functionals）的本质区别**：后者用**梯度训练的元模型**生成/处理权重；WSP 用**通用前沿 LLM 的推理能力**，无元训练、无梯度。本论文的特殊位置是"LLM 只写编译器（元设计），权重的值来自数据统计（估计），最后仍由梯度下降精修"——是 WSP 与统计学习、元学习三者交汇的折中方案。
6. **定位一句话**："LLM 写编译器生成初始权重（WSP）+ 冻结统计表（COUNT 谱系）+ 免训练编辑层（GRACE/WISE 谱系）"的组合在本谱系中独此一份；其代价与边界同样清晰：表格只改善联想式任务与困惑度，**不改善多步推理**；编辑层要求 subject 逐字出现、答案逐字输出。

---

## 1. 论文自身要点（用于定位的锚点）

- 作者：Youngseong Kim（独立研究者）；发布于 Preprints.org（**未同行评审**），2026-11-30。
- 方法链条：Gemini 4 Neon（[模型卡](https://deepmind.google/models/model-cards/gemini-4-neon/)）设计编译器 P → P 把 FineWeb-Edu 前 31.8B tokens 编译成 7.96 GiB 冻结稀疏哈希表 T（SplitMix64 哈希、PPMI/SVD-128 几何，编译在免费 CPU VM 上完成，合并 5.4h）→ 12 层 768 宽 Transformer（103.25M 参数，GQA+QK-norm+RoPE）在 10B 未见 tokens 上训练（单卡 A100，23.6h，Muon+AdamW）→ 第四层后 Engram 块回写 + 输出端 18 通道门控 logit 融合（softplus 门，通道随机 drop 0.12）→ 免训练外部编辑层（subject tokens + 隐藏态键 + answer tokens；cosine ≥ 0.93 触发，margin 1.5 推 logit）。
- 结果：word-level PPL 52.11 → 46.41（−11%，Kaplan 缩放律等价于 1.5× 参数量）；10 任务零样本均值 54.87 → 56.11（+1.24，SciQ +3.4、ART +2.5、CSQA +2.0）；表越大 PPL 持续下降、无饱和迹象，但 dev 精度走平；WikiBigEdit T1 上 10,000 顺序编辑：update 99.9 / rephrase 97.4 / persona 89.9 / loc-keep 98.2，PPL 变动 0.003%，12 ms/条（T4）。
- 负结果与局限：把事实写进表只有 4.8% 召回；表格对多步推理无增益；编辑层对别名/反问/多跳/自由文本失效；单规模、单语料、单编译器；表占 7.96 GiB GPU 内存；baseline 参数量与算力对齐但数据量不对齐（表总结了 baseline 未见的 31.8B tokens）。

---

## 2. 谱系一：WSP 起源——2026 年"LLM 原生读写权重"集群

### 2.1 起点博客：Sparks of Weight-Space Programming

- **出处**：Rikiya Takehi、Jayden Teoh、Alex Zhang、Omar Khattab（均 MIT CSAIL，含 DSPy 作者 Khattab），博客发布于 **2026-11-02**，[原文](https://rikiyat.github.io/blog/weight-space-programming/)；完整实验日志 [github.com/RikiyaT/lm_understand-logs](https://github.com/RikiyaT/lm_understand-logs)。
- **核心思想**：把权重当作"程序"——LLM 像程序员读代码一样**读**权重（判断网络被训练来做什么）、像改代码一样**写/改**权重，全程无梯度、有时连环境反馈都没有。8 个实验：读（从 17,253 个权重认出 Breakout；从 DDPM 权重认出生成的形状；从去掉首尾层的 7.2M 参数 LM 中间层认出训练语言并准确定位 3.1 等 induction heads；借助注意力模式区分谄媚模型）→ 写（一次性改 3.5% 权重修复卡坡小车，1024/1024 集成功；零样本手写 MinAtar 网络碾压 PPO 100M 步，Breakout 517.4 vs 25.3；在 1.48M 参数规模为 9×9 围棋手写 336 行 Python 权重程序，50 次前向预算内击败 20M 局训练的 PPO）→ 改（GPT-6 Astra 诊断 Qwen3.5-0.8B 的"思维循环"病灶并仅改 0.016%（131,072/0.8B）权重，MATH-500 7.9%→48.1%、GSM8K 13.8%→67.1%、IFEval 21.0%→62.3%；诚实负结果：对 Gemma 3 270M 无法提升——"编辑能移除障碍，不能凭空添加能力"）。
- **反响**（博客 2026-11-12 增补的"Response to Comments"）：Simon Willison 复现并撰文（[simonwillison.net/2026/Nov/3/qwen-can-interpret-model-weights/](https://simonwillison.net/2026/Nov/3/qwen-can-interpret-model-weights/)）；Hugging Face 官方演示 [akhaliq/weight-space-programming-demo](https://huggingface.co/spaces/akhaliq/weight-space-programming-demo)；多路复现（Matin Khajavi、statsleelab）；扩展至机器人策略（SII/SJTU/HKU）、量子电路（Penn State, [arXiv 2611.11537](https://arxiv.org/abs/2611.11537)）、从零手写 Transformer（Chandan Singh, [csinva/weight-space-programming-autoresearch](https://github.com/csinva/weight-space-programming-autoresearch)）；催生基准 IWIBench（[arXiv 2611.08647](https://arxiv.org/abs/2611.08647)）与医学应用（Charité [arXiv 2611.12066](https://arxiv.org/abs/2611.12066)、Henry Ford Health [arXiv 2611.05341](https://arxiv.org/abs/2611.05341)、EPFL [arXiv 2611.13758](https://arxiv.org/abs/2611.13758)）；博客自述已知相关工作"上百篇"。
- **与本论文的关系**：定义术语与问题设定（WSP = 无梯度读写权重）。但 Sparks 停留在"LLM 逐值推理权重"——规模上限 ~1.5M 权重、或对现有模型做 0.016% 稀疏修补；**从未用于从零构建 LM，也不使用语料统计**。本论文把 WSP 变成"LLM 写一个把语料统计编译为权重的编译器"，绕开了"逐值写权重"的上下文长度瓶颈。

### 2.2 博客自认的远祖（见其 Background 部分）

- 机械化可解释性读权重（causal tracing、circuits）；以 trained 模型读权重/解释神经元的工作；fast weight programmers（见 §6.3，Sparks FAQ 明确与之划界："Python 是推理工具而非优化工具"）；[AdderBoard](https://arxiv.org/abs/2301.05062)（coding agent 手工设定微型可读 Transformer 的权重——博客称为"最简形式的 WSP"）；[hypernetworks](https://arxiv.org/abs/2102.11174)（博客引用为"由专门训练的网络来写权重"的传统路线）。**这四条恰好构成本报告 §6 的前史**。

---

## 3. 谱系二：冻结统计表 / 计数辅助语言模型

### 3.1 经典 n-gram LM 与统计平滑（1950s–2013）

- **Jelinek & Mercer 插值（1980）、Katz backoff（1987）、Kneser-Ney 平滑（1995）**：计数统计作为概率知识的压缩形式；Chen & Goodman（1999）确立 KN 平滑的实证地位。
- **KenLM（Heafield, ACL 2013, [P13-2121](https://aclanthology.org/P13-2121/)）**：把大规模计数 n-gram 模型工程化为紧凑位压缩表示，数十 GiB 级计数表在 CPU/内存上高效查询——与本论文"7.96 GiB 哈希表 + CPU 编译、GPU 驻留"的工程形态一脉相承。
- **意义**：本论文表格的"计数 → 稀疏哈希 → 查询得分"骨架，就是经典 n-gram LM 的数据结构；差异是查询键与通道由 LLM 设计、且输出被神经网络门控融合而非直接插值。

### 3.2 神经-计数混合（2016–2022）

- **Neubig & Dyer, EMNLP 2016**《Generalizing and Hybridizing Count-based and Neural Language Models》（[D16-1124](https://aclanthology.org/D16-1124/)）：用"可微插值"把计数 n-gram 模型与神经 LM 在概率空间杂交，提出 generic n-gram 先验，让神经网络学会在什么位置信任计数统计。**这是"神经网络门控信任计数表"思想的直系祖先**——本论文的 18 通道 softplus 门（公式 5：每位置学习对每通道的信任度）正是这一思路在 Transformer 时代的规模化版本。
- **N-Grammer（Roy et al., 2022, [arXiv 2207.06366](https://arxiv.org/abs/2207.06366)）**：把潜在 n-gram 嵌入（乘积量化哈希）作为额外输入增强 Transformer——"统计/符号记忆作为网络输入"的中间形态。
- **Li et al., EMNLP 2022 Findings**《Residual Learning of Neural Text Generation with n-gram Language Model》（[2022.findings-emnlp.109](https://aclanthology.org/2022.findings-emnlp.109/)，pp. 1523–1533）：神经 LM 学习拟合 **n-gram 模型与真实分布的残差**；换领域时**直接换 n-gram 模型**实现免训练领域适应。本论文与之共享两件事：冻结统计与可训练网络分工、统计源可整体替换（论文的"rule 通道运行时热替换"与 COUNT 的"换表即换域"同理）。

### 3.3 The COUNT（2026）——最近的直接近邻

- **出处**：Ian Magnusson、Noah A. Smith、Pang Wei Koh，《The COUNT: Counting N-grams Unlocks Scaling on Host Memory and Training-Free Adaptation》，[arXiv 2610.20456](https://arxiv.org/abs/2610.20456)，2026-10-14。
- **核心思想**：n-gram（最高 6 阶）计数表冻结存放在**主机内存**，把"语料频率加权的 unembedding 加权和"作为额外输入嵌入注入 60M–1B 参数 LM；同算力预算下改善幅度相当于 57% 额外算力；推理时换领域计数表即**免训练领域适应**。
- **与本论文的关系**：本论文引用 [2] 并自述"combines the two ideas"（WSP + 冻结 n-gram 统计）。但论文也明确批评其边界：COUNT 的统计**由人手固定为 n-gram**、且**未演示事实级编辑**。本论文的增量：18 通道由 LLM 设计（skip-gram、同义词簇、概念共现、规则、文档内上下文）；表值经门控融入 logits 并经 Engram 块回写隐藏流；更关键的负结果——论文 §5 实测"把事实写进计数表行"（COUNT 思路的自然延伸）只有 4.8% 召回，原因是问题模板前缀导致键碰撞、且单条事实被数十亿 token 的计数淹没。

---

## 4. 谱系三：检索 / 条件记忆增强

### 4.1 经典一脉（2019–2022）

- **Large Memory Layers with Product Keys（Lample et al., NeurIPS 2019, [arXiv 1907.05242](https://arxiv.org/abs/1907.05242)）**：product-key 稀疏寻址的大规模可学习键值记忆层，"内存/参数与计算解耦"的工程源头。
- **kNN-LM（Khandelwal et al., ICLR 2020, [arXiv 1911.00172](https://arxiv.org/abs/1911.00172)）**：《Generalization through Memorization》——把训练语料做成 datastore，推理时 kNN 检索插值 logits，"不用梯度就把事实装进模型"。**这是"外置记忆提升 LM"的范式开创者**，也是"检索比微调更懂事实"的早期证据。
- **RETRO（Borgeaud et al., ICML 2022, [arXiv 2112.04426](https://arxiv.org/abs/2112.04426)；[DeepMind 博客](https://deepmind.google/blog/improving-language-models-by-retrieving-from-trillions-of-tokens/)）**：从万亿 token 检索近邻块做 chunked cross-attention，把"外部数据"变成架构原语。
- **Memorizing Transformers（Wu et al., ICLR 2022, [arXiv 2203.08913](https://arxiv.org/abs/2203.08913)）**：kNN 记忆直接接入 Transformer 层内。
- **共同点**：记忆可训练（嵌入）或从数据构造（datastore），但记忆**不参与梯度**或只轻量参与；本论文的表格属于"从数据构造、完全冻结"的一极，且把"检索"压缩为确定性哈希查找（无 top-k 近邻搜索开销）。

### 4.2 Conditional Memory（Engram, 2026）——块级设计来源

- **出处**：Xin Cheng、Rui Tian、Wangding Zeng、Damai Dai 等（DeepSeek 系作者群），《Conditional Memory via Scalable Lookup: A New Axis of Sparsity for LLMs》，[arXiv 2601.07372](https://arxiv.org/abs/2601.07372)，v1 2026-01-12，v2 2026-07-12。
- **核心思想**：Engram 模块把经典 n-gram 嵌入现代化为 O(1) 查找的条件记忆，作为与 MoE 正交的"稀疏性第二轴"；Sparsity Allocation 问题给出 U 形缩放律；Engram 扩到 27B 参数后在同参同 FLOPs 下胜 MoE 基线；机械可解释性分析显示其替骨干的浅层卸下静态重建负担、等效加深网络，并释放注意力给长上下文（Multi-Query NIAH 84.2→97.0）。
- **与本论文的关系**：论文 [5] 明确"我们的 Engram block 遵循其门控（检索嵌入与当前隐藏态对比）与短卷积，但读取冻结表而非可学习 n-gram 嵌入"。**这是本论文唯一的层内结构借用以外的模块级借用**，也是论文与 2026 年 DeepSeek 系"条件记忆"热点的连接点。

### 4.3 EngramEdit（2026）——同族但路线相反

- **出处**：Hongru Cai 等，《EngramEdit: Decoupled Knowledge Updates in LLMs through Conditional Memory》，[arXiv 2610.10533](https://arxiv.org/abs/2610.10533)，2026-10-07。
- **核心思想**：把 Engram 的**可学习 n-gram 嵌入**当作可编辑知识接口——计算目标记忆表示（多表达式一致预测新事实），再联合更新共享 n-gram 嵌入，对高频复用嵌入加重惩罚以保护无关知识；近完美编辑成功率、跨表达式与多跳可用（CoT 下约为最强基线 3 倍）、长期积累下泛化能力大体保持。
- **与本论文的关系**：同一"条件记忆 = 知识解耦"命题的两条路线。EngramEdit 编辑**可学习嵌入**（仍需优化）；本论文证明在**冻结计数表**中写事实失败（4.8%），故把知识放在表外的纯数据记录层（§5）。论文 [27] 引用的同时明确与之分道：**"Unlike EngramEdit, it keeps facts outside the n-gram memory."**

---

## 5. 谱系四：知识编辑 / 终身编辑（为什么微调遗忘、编辑层不遗忘）

### 5.1 定位-编辑家族（改权重）

- **ROME（Meng et al., NeurIPS 2022, [arXiv 2202.05262](https://arxiv.org/abs/2202.05262)）**：causal tracing 定位事实存于中层 MLP 的关键层 l*；把事实建模为键值对 (k*, v*)，以约束最小二乘改写 W 使新键激活新值（v* = argmin ‖W_k v − k*‖）；单条编辑精准、但**编辑序列一长即崩溃**（论文 [20] 引证）。
- **MEMIT（Meng et al., ICLR 2023, [arXiv 2210.07229](https://arxiv.org/abs/2210.07229)）**：把更新摊到多层、闭式解且约束更新幅度，支持上千条批量编辑；长期流式编辑仍退化。
- **UltraEdit（Gu et al., TMLR 2026, [arXiv 2505.14679](https://arxiv.org/abs/2505.14679)）**：训练无关、subject 无关（无需 subject 嵌入）、闭式更新的终身权重编辑，稳定性远超 ROME/MEMIT；但仍是**改骨干权重**一族，编辑规模极长时仍受共享权重的干扰累积限制。
- **MEND（Mitchell et al., ICLR 2022, [arXiv 2110.11309](https://arxiv.org/abs/2110.11309)）**：训练一个**超网络编辑器**，把（编辑输入、梯度）映射为低秩权重更新——元学习与知识编辑的交点（同时属于 §6 谱系）。
- **为什么微调/LoRA 必然灾难性遗忘（本论文 §6.3 实测 + Thede et al., ICML 2025 分析）**：事实存储在 MLP 共享权重中，一个事实的梯度更新会覆写同层存储的其他关联；顺序微调 10,000 条后 recall 掉到 34%（LoRA 仅 22–24%）、无关问题几乎全部被改（loc-keep ≈ 0）、PPL 爆炸至 1000+。Thede et al.《Understanding the Limits of Lifelong Knowledge Editing in LLMs》（ICML 2025；数据集 [WikiBigEdit](https://huggingface.co/datasets/lukasthede/WikiBigEdit)）的核心结论：**权重编辑无法在长编辑流上存活，简单检索增强在规模上反而胜过专门编辑器**。本论文把这一结论落到自己架构里：编辑不进权重、不进表格，而在**模型之外的纯数据记录**，因此"物理上不可能"干扰旧知识（loc-keep 98.2%、PPL 变动 0.003%）。

### 5.2 检索/侧记忆家族（外置知识，本论文所属）

- **SERAC（Mitchell et al., ICML 2022, [arXiv 2205.12653](https://arxiv.org/abs/2205.12653)）**：编辑存进外部 counterfactual 模型 + 范围分类器，路由到外置编辑缓存。
- **GRACE（Hartvigsen et al., NeurIPS 2023, [arXiv 2211.09960](https://arxiv.org/abs/2211.09960)）**：单层 **离散键 + 学习得到的替换值** 代码本，deferral 机制路由编辑查询；键离散、值可训练。
- **WISE（Wang et al., NeurIPS 2024, [arXiv 2405.14768](https://arxiv.org/abs/2405.14768)）**：复制一个"侧记忆 MLP"，学习键并按隐藏态匹配把查询路由到侧 MLP 输出，主 MLP 不动。
- **BiSpace（Che et al., [arXiv 2611.25861](https://arxiv.org/abs/2611.25861), 2026）**：句编码器检索每条编辑的学习值向量，"检索 + 紧凑记忆"的最新迭代。
- **本论文编辑层 vs 上述四者（论文 §7 自述 + GitHub README）**：① **零训练**——GRACE/WISE/SERAC/BiSpace 都要训练键/值/分类器，本层每事实仅一次前向（12 ms）取隐藏态键，无梯度步；② **答案存为 token 序列**而非隐向量或权重，人/LLM 可直接写、查、删（记录即数据）；③ **subject-span 逐字触发**（前 64 token 内、词边界校验、存带/不带前导空格两种形态）+ 原始隐藏态余弦键（τ=0.93），因此不需要模板统计即可静默于自由文本。与 EngramEdit 的分野见 §4.3。

---

## 6. 谱系五：元学习与权重生成（"权重由别的东西写出来"的学术前史）

### 6.1 经典奠基（2016–2021）

- **HyperNetworks（Ha, Dai & Le, ICLR 2017, [arXiv 1609.09106](https://arxiv.org/abs/1609.09106)）**：一个网络**生成**另一个网络的权重——"权重是另一模型的输出"。范式源头；Sparks 博客也将其列为传统路线代表。
- **MetaInit（Dauphin & Schoenholz, ICML 2019, [arXiv 1902.04615](https://arxiv.org/abs/1902.04615)）**：在合成任务上**学习好的初始化**，使训练即使不调学习率也稳定——"初始化本身可被学习"的直接前例。
- **Weight-Agnostic Neural Networks（Gaier & Ha, NeurIPS 2019, [arXiv 1906.04358](https://arxiv.org/abs/1906.04358)）**：演化出**权重值无关**也能完成任务的架构——权重退化、架构/程序才是本体；与"权重即程序"哲学共振。
- **Growing Neural Cellular Automata（Mordvintsev et al., Distill 2020, [Distill](https://distill.pub/2020/growing-ca/) / [arXiv 2002.04761](https://arxiv.org/abs/2002.04761)）**：每个细胞的更新规则是小型网络，规则即程序；"网络作为可解释程序"的视觉化典范（iWSP 的精神祖先之一）。
- **GradInit（Zhu et al., NeurIPS 2021, [arXiv 2102.08536](https://arxiv.org/abs/2102.08536)）**：用**梯度范数信号**学习各层初始缩放，使大网络训练稳定——"初始化由训练信号之外的元过程决定"。

### 6.2 权重空间学习 / neural functionals（2021–2024）

- **Hyper-Representations（Schürholt et al., NeurIPS 2021, [arXiv 2110.15277](https://arxiv.org/abs/2110.15277)）**：自监督学习**权重向量**的表征以预测模型属性——"把权重当数据"的机器化开端（但其读取器是 trained 编码器，非通用 LLM）。
- **Permutation Equivariant Neural Functionals（Zhou et al., NeurIPS 2023, [arXiv 2302.14040](https://arxiv.org/abs/2302.14040)）**与 **Neural Functional Transformers（[arXiv 2305.13546](https://arxiv.org/abs/2305.13546)）**、**Graph Metanetworks（Lim et al., NeurIPS 2023, [arXiv 2302.06110](https://arxiv.org/abs/2302.06110)）**：以置换等变为对称性先验，训练**元网络**在权重空间上做预测/生成/编辑，突破权重规模门槛。
- **参数生成扩散/生成模型（Kofinas et al., [arXiv 2209.12892](https://arxiv.org/abs/2209.12892), 2022；Kofinas et al., ICML 2024《Learning to Learn with Neural Functionals》, [arXiv 2312.05375](https://arxiv.org/abs/2312.05375)）**：用扩散/神经函数直接**采样/生成**整份 checkpoint——"权重即生成对象"的最新高峰。
- **共性**：以上全部依赖**梯度训练的元模型** + 大量权重样本/合成数据集。**本论文（与 WSP 整体）的分野**：元设计者换成**通用前沿 LLM 的推理**——没有元训练、没有权重数据集、不产生梯度；LLM 只写编译器，数值来自语料统计，最后仍保留梯度训练做精修。因此本论文不是 hypernetwork 路线，而是"**人类可读的元程序（编译器）替代元模型**"路线。

### 6.3 快速权重与神经程序员（深层哲学祖先）

- **Schmidhuber, 1992**《Learning to control fast-weight memories》：一个网络作为**程序**修改另一个网络的快速权重——"权重是程序"的最早表述之一。
- **Fast Weight Programmers（Irie et al., ICML 2021, [arXiv 2105.06210](https://arxiv.org/abs/2105.06210)）**：慢网络把快网络当作可写存储来"编程"（近年 LLM 提示驱动版本的直接前身）；Sparks 博客 FAQ 明确以"无梯度、无专职训练网络"与之划界。

---

## 7. 谱系六：可解释 WSP（iWSP）

- **出处**：Yash Mehta、Chandan Singh、Weijia Xu、Richard J. Antonello、Adeen Flinker、Nima Mesgarani、Michael F. Bonner、Nebojsa Jojic、Jianfeng Gao，《Interpretable weight-space programming builds transparent transformers and brain encoding models》，[arXiv 2611.18114](https://arxiv.org/abs/2611.18114)，2026-11-13。
- **核心思想**：LLM 代理**迭代地**用代码显式编写权重与特征，**完全无反向传播**，像人类科学家一样假设、手工构建、基于试验结果修正；用于构建可审计的小型 Transformer（算术、情感分类）与大脑编码模型（视觉皮层、语言 fMRI、听觉 ECoG），LLM 审计确认可解释性。
- **与本论文的关系**：论文 [23] 指出两点差异——(a) iWSP 是**迭代代理、逐值编程**，目标是**可解释性**；本论文是**单次设计编译器 + 统计填充**，目标是**语言建模**；(b) **iWSP 显式校验其重建网络"不通过训练或语料统计计算权重"**——即 iWSP 刻意排除统计来源，而本论文恰恰引入统计来源。两者构成 WSP 光谱的两端：**推理写值（Sparks/iWSP）↔ 统计估值（本论文）**。

---

## 8. 本论文在谱系中的独特定位

### 8.1 三重组合（本谱系中独此一份）

| 维度 | 最近邻 | 本论文的差异 |
|---|---|---|
| **谁来写权重** | Sparks（LLM 逐值推理，≤1.5M 权重）；iWSP（LLM 迭代编程，可解释优先） | LLM **只写编译器**（通道定义、哈希、编码），权重值由语料统计生成——绕开上下文瓶颈、可扩至 8 GB |
| **权重是什么** | COUNT（手工 n-gram 计数，1 类统计）；Engram（可学习 n-gram 嵌入）；kNN-LM（训练语料 datastore） | LLM 设计的 **18 通道冻结统计表**（n-gram/skip-gram/同义词簇/概念/规则/文档内上下文），97% 存储字节零梯度 |
| **网络与统计如何结合** | Neubig & Dyer（可微插值）；Li et al.（残差）；COUNT（加性输入） | **门控 logit 融合（18 通道 + softplus 门）+ Engram 块回写隐藏流**，网络逐位置学习信任度 |
| **知识更新** | GRACE/WISE/SERAC/BiSpace（需训练键值/路由）；EngramEdit（优化嵌入）；ROME/MEMIT/UltraEdit（改骨干权重） | **零梯度外部记录**（subject tokens + 隐藏态键 + answer tokens），答案即 token、记录即数据，10K 条流式编辑不退化 |

### 8.2 定位陈述

本论文处在 **WSP（LLM 写权重程序）× 冻结统计记忆（COUNT/n-gram 谱系）× 检索式知识编辑（GRACE/WISE 谱系）** 三线交汇处，并给出两个此前缺位的实证节点：

1. **"LLM 写编译器"是 WSP 从玩具规模走向真实 LM 的规模化捷径**：LLM 不写 80 亿个权重值，只写几百行决定"统计什么、如何编码"的程序；统计保底、梯度精修。代价是 LLM 的贡献从"推理具体值"降级为"元设计特征"，能力增益主要来自统计本身——论文自己的消融也显示表越大 PPL 越低但 dev 精度走平，说明收益来自语料统计冗余而非 LLM 的洞察深度（LLM 的作用无法从这些实验中单独归因，见 §10 缺口）。
2. **"编辑层"完成了 COUNT 谱系未能给出的负结果闭环**：写表失败（模板前缀碰撞 + 计数淹没，4.8%）→ 知识必须留在表外 → 免训练记录层取得检索家族的记录级结果（99.9% recall 且 loc-keep 98.2%），同时用 WikiBigEdit 10K 流实测坐实 Thede et al.（ICML 2025）"权重编辑不可持续"的结论（微调 recall 34%、PPL>1400）。

### 8.3 边界（论文自述 + 本调研补充）

- 表格改善困惑度与联想式任务，**对多步推理零增益**；编辑层依赖 subject 逐字出现、答案逐字输出，对别名/反问/多跳/自由文本失效。
- 只验证单一规模（103M + 10B tokens）、单一语料、单一 LLM（Gemini 4 Neon）设计的单一编译器；baseline 数据预算不对齐。
- 7.96 GiB 表驻留 GPU 内存与网络抢容量，CPU/磁盘 offload 的延迟未测。
- 未同行评审；权重与 8 GB 表尚未发布；发布仅 2 天，尚无可查证的第三方引用/复现。

---

## 9. 谱系图（mermaid）

```mermaid
flowchart TB
  PAPER["本论文<br/>LLM 写编译器生成初始权重<br/>Kim 2026-11-30 (Preprints.org)"]

  subgraph S1["① WSP 起源（2026）"]
    SPARKS["Sparks of WSP<br/>Takehi/Teoh/Zhang/Khattab, MIT CSAIL<br/>2026-11-02 博客"]
    IWSP["iWSP 可解释权重编程<br/>Mehta et al., arXiv 2611.18114<br/>2026-11-13"]
    SPARKS --> IWSP
  end

  subgraph S2["② 冻结统计 / 计数 LM"]
    KN["Kneser-Ney 1995<br/>KenLM (Heafield ACL 2013)"]
    ND16["Neubig & Dyer EMNLP 2016<br/>计数×神经可微插值"]
    NG["N-Grammer 2022"]
    LI22["Li et al. EMNLP22 Findings<br/>n-gram 残差学习"]
    COUNT["The COUNT<br/>Magnusson/Smith/Koh<br/>arXiv 2610.20456 (2026-10)"]
    KN --> ND16 --> NG --> LI22 --> COUNT
  end

  subgraph S3["③ 检索 / 条件记忆"]
    ML["Memory Layers<br/>Lample et al. NeurIPS 2019"]
    KNN["kNN-LM<br/>Khandelwal et al. ICLR 2020"]
    RETRO["RETRO 2022<br/>Memorizing Transformers 2022"]
    ENGRAM["Conditional Memory (Engram)<br/>Cheng et al. arXiv 2601.07372 (2026)"]
    ENGEDIT["EngramEdit<br/>Cai et al. arXiv 2610.10533 (2026)"]
    ML --> KNN --> RETRO --> ENGRAM --> ENGEDIT
  end

  subgraph S4["④ 知识编辑 / 终身编辑"]
    ROMEMEMIT["ROME NeurIPS 2022 / MEMIT ICLR 2023<br/>定位-编辑（改权重）"]
    MEND["MEND ICLR 2022<br/>超网络编辑器"]
    ULTRA["UltraEdit TMLR 2026<br/>闭式终身编辑"]
    SERAC["SERAC ICML 2022"]
    GRACE["GRACE NeurIPS 2023"]
    WISE["WISE NeurIPS 2024"]
    BISPACE["BiSpace arXiv 2611.25861 (2026)"]
    LIMITS["Thede et al. ICML 2025<br/>权重编辑在长流上必然失效"]
    ROMEMEMIT --> ULTRA --> LIMITS
    SERAC --> GRACE --> WISE --> BISPACE
  end

  subgraph S5["⑤ 元学习与权重生成"]
    FW["Schmidhuber 1992 快速权重<br/>Fast Weight Programmers ICML 2021"]
    HYP["HyperNetworks<br/>Ha/Dai/Le ICLR 2017"]
    INIT["MetaInit ICML 2019<br/>WANN NeurIPS 2019<br/>GradInit NeurIPS 2021"]
    WSLEARN["权重空间学习<br/>Schürholt NeurIPS 2021<br/>NFN/NFT NeurIPS 2023<br/>Kofinas 2022/2024"]
    FW --> HYP --> INIT --> WSLEARN
  end

  SPARKS --> PAPER
  IWSP --> PAPER
  COUNT --> PAPER
  LI22 --> PAPER
  ENGRAM --> PAPER
  ENGEDIT --> PAPER
  GRACE --> PAPER
  WISE --> PAPER
  LIMITS --> PAPER
  WSLEARN -. "LLM 推理取代 trained 元模型" .-> PAPER
  KN -.-> PAPER

  classDef target fill:#ffd,stroke:#b90,stroke-width:2px;
  class PAPER target;
```

## 10. 术语表

| 术语 | 含义（本文语境） |
|---|---|
| **WSP (Weight-Space Programming)** | 前沿 LLM 把网络权重当"程序"直接读/写，不经梯度下降（Sparks 博客 2026-11 提出，自述为"概念"而非"方法"） |
| **iWSP** | Interpretable WSP：LLM 代理迭代手写权重与特征以构建可解释模型，显式排除训练/语料统计（arXiv 2611.18114） |
| **Programmed weights / Learned weights** | 本论文二分：编程权重 T=P(D)（冻结统计表，97% 存储字节，零梯度）vs 学习权重 θ（103M Transformer，梯度训练） |
| **Table model (T) / baseline (B)** | 带表模型（103.25M + 7.96 GiB 表）vs 同参数量（103.34M，MLP 加宽）无表基线，同 10B tokens 同调度 |
| **Engram block** | 沿自 Cheng et al. 2601.07372 的门控+短卷积模块：把表命中回写隐藏流，键-隐藏态余弦门控（本文改读冻结表） |
| **Gated logit fusion** | 18 通道得分经 softplus 门加性融合进输出 logits；repetition 门恒负、rule 通道无匹配时门为 0 |
| **COUNT** | Magnusson/Smith/Koh 2610.20456：冻结 n-gram 计数表放主机内存、unembedding 加权和注入 LM、换表即换域 |
| **WikiBigEdit** | Thede et al.（ICML 2025）的终身编辑基准（Wikidata 变更事实流），论文用 T1 时间步 10,000 条顺序编辑 |
| **Locate-then-edit** | ROME/MEMIT 家族：causal tracing 定位事实所在 MLP 层，闭式重写键值 |
| **Retrieval/side-memory editors** | SERAC/GRACE/WISE/BiSpace 家族：编辑放在骨干外，键路由到外置值/侧 MLP |
| **loc keep** | 无关问题的答案保持率（抗干扰指标）；微调/LoRA 在 10K 编辑后 ≈0，编辑层 98.2% |
| **Training-free editing** | 每条编辑零梯度步；本文 12 ms/条（一次前向取隐藏态键），对比 FT 25–28 ms、LoRA ≈175 ms（同 T4） |
| **PPMI / SVD-128** | 表格编译器用的共现加权（正点互信息）与 128 维 SVD 几何，用于同义词簇/概念通道与嵌入初始化 |

## 11. 信息缺口与注意事项

1. **原文访问**：preprints.org 主站对爬虫返回 403，本调研基于 paper.txt 全文提取 + GitHub + 项目主页；如需引用个别语句建议人工打开 PDF 复核（本地路径见任务说明）。
2. **口径差异**：GitHub README 报告的测试 PPL 为 16.43/17.88、编辑前 PPL 17.20/18.63，与论文的 46.41/52.11、47.19/52.58 不同——应为 **token 级 vs word 级** PPL 的归一化差异，README 未标注口径，引用时勿混用。
3. **LLM 编译器过程不可归因**：论文未公开 Gemini 4 Neon 设计编译器的完整对话/迭代记录，无法判断收益中"LLM 的设计洞察"与"统计冗余"各占多少；表越大 PPL 越低但 dev 精度走平，提示收益主要来自统计。
4. **近邻谱系的部分条目仅凭博客转述**：IWIBench（2611.08647）、量子电路（2611.11537）、医学应用（2611.05341/2611.12066/2611.13758）等 arXiv 号取自 Sparks 博客的 Response 段，未经逐一打开核实。
5. **发布状态**：T/B 权重（~200 MB）与 8 GB 表**尚未发布**（README 明示）；论文发布仅 2 天，暂无第三方引用/复现数据（引文统计由 followup-tracker 负责）。
6. **未覆盖**：本文未深挖"LLM 设计架构/NAS"（LLM as architecture designer）交叉线、以及可逆/可微检索与神经图灵机等旁支——如后续需要可补。

---
*调研人：lineage-analyst · 2026-12-02 · 交付文件：research/lineage.md（本文件）*
