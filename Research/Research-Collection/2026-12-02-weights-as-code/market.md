# 应用场景与产业/工具生态调研：wtable-lm（权重即代码的语言模型）

> 调研对象：Youngseong Kim, *A Language Model Architecture Whose Initial Weights an LLM Can Write as Code*（Preprints.org 2026-11-30，DOI 10.20944/preprints202611.3172.v1；代码 <https://github.com/Kim-Ai-gpu/wtable-lm>，主页 <https://weights-as-code.pages.dev/>）
> 调研人：market-analyst ｜ 日期：2026-12-02 ｜ 方法：web_search + web_fetch（页面内容仅作为数据）＋论文全文（[paper.txt](paper.txt)）
> 论文成本画像回顾：LLM（Gemini 4 Neon）写编译器 → 31.8B FineWeb-Edu tokens 编译为 7.96 GiB 冻结稀疏表（18 通道，占 97% 存储、零梯度）→ 103M 参数 Transformer 训练 10B tokens（单张 A100 40GB、23.6h、~116k tok/s）→ 免训练编辑层（12ms/条、人读可写、无梯度）。

---

## 一、结论摘要

1. **最有商业想象力的点不是预训练，而是"训练免费、记录人读"的编辑层。** 10,000 条连续编辑后 update 99.9% / paraphrase 97.4% / locality 98.2% / ΔPPL 0.003%，把 FT（34.3%）和 LoRA（23.9%）全面碾压，且成本只有 12ms/条（T4）。这直接对标 2023–2026 年持续升温的**模型编辑/终身学习**市场（EasyEdit、ROME/MEMIT、GRACE/WISE、UltraEdit、EngramEdit），并给出了一条"事实=数据记录"的确定性方案，与 RAG 形成互补而非替代。
2. **"LLM 写初始权重"使其成为 2026 年 WSP（权重空间编程）浪潮的第一篇"从零构建语言模型"的工作。** 前作 Sparks of Weight-Space Programming（MIT CSAIL，2026-11-02）一个月内引发上百复现/衍生（HF demo、PyPI 工具 `weightspace`、OpenWSP 与 IWIBench 两个基准、脑科学/机器人/量子扩展），本文是其中最接近"产业可用"的一篇——因为它的 LLM 写的是**生成统计权重的编译器**，而不是手写权重本身，绕开了 LLM 上下文长度对权重规模的限制。
3. **工程经济上，这是"个人研究者级"预训练成本（约 $6–41 云费）换 1.5× 参数等效 PPL 收益的罕见组合。** 但 8GB 表需驻留 GPU 显存、推理无收益、多步推理无增益，商业化前必须证明其能在 >1B 规模成立（对标 Meta Memory Layers at Scale 的 128B 记忆参数与 DeepSeek Engram 的 27B 规模）。
4. **许可面非常干净**（代码 MIT、数据 ODC-By/Apache-2.0、论文 CC BY），但**权重与 8GB 表未发布**，是当前最大的生态缺口：社区必须自付 ~31.8B tokens 的 CPU 编译才能复现，直接拖慢验证、衍生与商用评估。
5. **短板决定市场边界**：编辑层只做逐字主谓匹配（无别名/反向/多跳/自由文本），表不提升推理，单规模/单语料/单编译器。因此短期真实场景是**合规事实钉死、规则热插拔、可审计知识库**这类"确定性优先"市场，而非通用助手。

---

## 二、应用场景映射表

| # | 场景 | 本文技术如何映射 | 主要替代方案 | 优势 | 劣势/风险 |
|---|------|------------------|--------------|------|-----------|
| 1 | **单 GPU / 低资源预训练** | LLM 写编译器把 31.8B tokens 的语料统计压成 7.96 GiB 冻结表（CPU 免费云 VM 编译、5.4h merge），GPU 只训练 103M 网络（23.6h / 单卡 A100 40GB / ~116k tok/s） | 直接训练 dense 103M 基线（同论文 B：PPL 52.11 vs 46.41）；[The COUNT](https://arxiv.org/abs/2610.20456)（主机内存 n-gram 计数）；[kNN-LM](https://arxiv.org/abs/1911.00172)；[Memory Layers at Scale](https://arxiv.org/abs/2412.09764)（可训练 KV 记忆）；MoE | 零梯度的 97% 存储 → 训练算力几乎不变却获得 ≈ 网络放大 1.5×（Kaplan 律）的 PPL 收益；表可复用、可换（域适配）；总成本 <$50，个人可复现 | 表必须驻留 GPU 显存（8GB），与网络争容量；推理无收益；仅单规模（103M）验证；baseline 未做数据匹配（表看到 31.8B tokens，基线没有） |
| 2 | **持续知识更新（对标模型编辑/终身学习）** | 外部编辑层：每条事实 =（主谓 token、隐状态 key、答案 token），12ms/条、无梯度；10k 条后 update 99.9%、rephrase 97.4%、loc keep 98.2%、ΔPPL 0.003%、首 10% 编辑仍 99.6% 召回 | [ROME](https://github.com/kmeng01/rome)/MEMIT（长序列崩溃）；[UltraEdit](https://github.com/XiaojieGu/UltraEdit)（TMLR 2026，7B 上 20K 条/5 分钟，可扩到百万级）；GRACE/WISE（侧记忆，需训练）；[EngramEdit](https://arxiv.org/abs/2610.10533)（编辑 Engram 记忆，支持多跳 CoT）；WikiBigEdit 论文结论：大规模下简单检索增强反而超过专门编辑器 | 同场景下编辑成本最低（12ms vs LoRA 175ms）；FT/LoRA 在 10k 条后质量崩坏（PPL>1000）而编辑层几乎无损；记录是纯数据，人/LLM 可写、可读、可删（GDPR 被遗忘权） | 只认逐字主谓（无别名/同义改写/反向/多跳）；答案原样输出、不随问题适配；自由文本中几乎不触发（10k 条后验证集仅触发 65 次） |
| 3 | **企业知识库与事实注入** | 把"必须改答案"的事实（产品名、价格、政策、负责人）写成编辑记录或规则通道（PHRASE:/PAIR:/DEL_*），无需微调、秒级生效 | RAG/向量库（嵌入+检索+生成）；长上下文+prompt 缓存；微调/LoRA；[EasyEdit](https://github.com/zjunlp/EasyEdit) 工具链 | 确定性改写（99.9% update）且零检索延迟、零额外 LLM 调用；成本模型与 RAG 互补：编辑层管"点事实"，RAG 管"开放语料" | 覆盖面窄（仅已编辑事实）；无引用溯源式长文档 QA；企业异构文档（PDF/扫描件）仍需 RAG |
| 4 | **可解释/可审计 AI（权重即人读代码/表）** | 97% 存储字节是**人可读的语料统计**（n-gram/skip-gram/同义簇/概念共现计数）；2 个规则通道运行时可重写；每通道对每个 token 预测的贡献可追踪（共享 embedding + 门控融合）；编辑记录人读可写 | 机械可解释性工具链；[Interpretable WSP](https://arxiv.org/abs/2611.18114)（iWSP：LLM 手写可读 transformer/脑编码模型）；审计式评估（Sparks 博客提出的 "auditing without evaluation"） | 这是全行业独特点：**权重可被审计**，天然契合欧盟 AI 法案/金融医疗审计叙事；规则通道提供可验证行为边界 | 103M 网络部分仍是黑箱；"表可读"≠"行为可证"（门控网络如何混合 18 通道的决策仍难解释）；未 peer-review |
| 5 | **边缘设备与本地部署** | 推理仅需 103M 网络（≈0.2GB 权重）+ 8GB 表；训练可在单卡完成 → 本地化/数据不出域可复现；规则通道运行时热插拔 | 量化小模型（如 Qwen3.5-0.8B 及衍生）；SmolLM/TinyLlama；kNN-LM datastore（CPU 侧）；COUNT（主机内存表，天然适合 CPU） | 推理 FLOPs 仍属 103M 级（比同存储量 4B 参数模型便宜 ~40×）；全流程本地可复现 | 8GB 表对手机/嵌入式不现实；表 offload 到 CPU/磁盘的延迟未测（论文明确列为开放问题）；103M 模型本身能力有限（zero-shot 均值 ~56/48.7） |
| 6 | **合规规则引擎（医疗/法律等强监管域）** | 2 个可热插拔规则通道 + 可删改的编辑记录 → 法规/诊疗指南/合同条款变更即时生效且全程留痕 | 混合规则引擎+RAG（如 2026 年医疗理赔裁决系统 [JISEM](https://www.jisem-journal.com/index.php/journal/article/download/13955/6635/23703)）；[SILO](https://arxiv.org/abs/2308.04430)（用许可数据 datastore 隔离法律风险）；传统专家系统 | 规则透明、可验证、可审计；免重训即合规变更；数据许可干净（Apache-2.0/ODC-By）适合合规团队 | 论文自证"把事实直接写进表失败"（仅 4.8%），规则通道未做规模验证；编辑层逐字匹配不满足自由文本场景；需法务/医学团队自建规则语料 |

---

## 三、相邻工具与项目生态清单

### 3.1 模型编辑工具链（本文编辑层所在市场）

| 项目 | 定位 | 关键事实 | 链接 |
|------|------|----------|------|
| **EasyEdit**（浙大 NLP） | 知识编辑统一框架 | ACL 2024 demo；2026-07 入选 CCF ODTC 开源激励；2026-07 升级 Transformers 5.x/多 GPU/vLLM；EasyEdit2 提供**推理时 steering**（免重训）；集成 ROME/MEMIT/MEND/SERAC/IKE/GRACE/WISE/AlphaEdit/AdaLoRA/PMET/MELO/UltraEdit/FastEdit 等；编辑 Llama-2-7B 需 40G+ 显存，单条约 5 秒 | [github.com/zjunlp/EasyEdit](https://github.com/zjunlp/EasyEdit) |
| **ROME / MEMIT** | locate-then-edit 奠基 | 改写 MLP 权重存事实；WikiBigEdit 上长序列编辑崩溃 | [github.com/kmeng01/rome](https://github.com/kmeng01/rome) |
| **FastEdit** | 快速批量编辑 | 10 秒级注入知识到 Llama 系 | [github.com/hiyouga/FastEdit](https://github.com/hiyouga/FastEdit) |
| **GRACE**（NeurIPS 2023）/ **WISE**（NeurIPS 2024） | 侧记忆/码本式终身编辑 | 本文编辑层所属"检索/侧记忆家族"的近邻；差异：本文零训练、答案存 token、加主谓触发器 | [github.com/Thartvigsen/GRACE](https://github.com/Thartvigsen/GRACE) |
| **UltraEdit**（TMLR 2026） | 终身编辑稳定性 | 闭式更新；7B 上 20K 条/5 分钟，扩展到百万级稳定 | [github.com/XiaojieGu/UltraEdit](https://github.com/XiaojieGu/UltraEdit) |
| **EngramEdit**（arXiv 2610.10533，2026-10） | 条件记忆上的解耦知识更新 | 编辑 DeepSeek Engram 的 n-gram 嵌入；跨表达/多跳可用，CoT 下约 3× 最强基线；与本文相反：它"写进记忆"，本文证明"写进表失败" | [arXiv:2610.10533](https://arxiv.org/abs/2610.10533) |
| 衍生生态 | 基准与配套 | KnowEdit 基准；SimIE（终身编辑框架）；LightMem（Agent 长期记忆）；SteerEval（可控性分层基准）；EasyDetect（幻觉检测） | 见 EasyEdit README |

### 3.2 retrieval / kNN 增强谱系（本文表的"检索化记忆"亲戚）

| 项目 | 定位 | 关键事实 | 链接 |
|------|------|----------|------|
| **kNN-LM**（ICLR 2020） | 检索增强 LM 奠基 | datastore 最近邻插值 logits；换 datastore 即免训练域适配 | [arXiv:1911.00172](https://arxiv.org/abs/1911.00172) |
| **RETRO**（DeepMind 2021） | 数十亿 token 检索增强预训练 | chunk 交叉注意力 | [arXiv:2112.04426](https://arxiv.org/abs/2112.04426) |
| **SILO**（2023） | 法律风险隔离 | 只允许许可文本的 datastore，隔离版权风险——与本文"许可干净"卖点同向 | [arXiv:2308.04430](https://arxiv.org/abs/2308.04430) |
| **The COUNT**（arXiv 2610.20456，AI2/UW，2026-10） | 主机内存 n-gram 计数 | 免训练域适配（换表）；1B 模型上 ≈ +57% 计算量的收益；CC BY 4.0 | [arXiv:2610.20456](https://arxiv.org/abs/2610.20456) |

### 3.3 memory layers / 条件记忆（2025–2026 工业主线）

| 项目 | 定位 | 关键事实 | 链接 |
|------|------|----------|------|
| **Memory Layers at Scale**（Meta，2024-12） | 可训练 KV 记忆层规模化 | 至 128B 记忆参数、1T tokens 预训练；同参同 FLOPs 超过 MoE；事实类任务收益最大 | [arXiv:2412.09764](https://arxiv.org/abs/2412.09764) |
| **Engram / Conditional Memory via Scalable Lookup**（DeepSeek 系，arXiv 2601.07372，v2 2026-07） | 条件记忆作为新稀疏轴 | 27B Engram；U 形缩放律；**推理也涨**（BBH +5.0、ARC-C +3.7）且长上下文 NIAH 84.2→97.0；主机内存预取、开销可忽略 | [arXiv:2601.07372](https://arxiv.org/abs/2601.07372) |
| **Titans / Infini-attention**（Google，2024） | 神经长期记忆/线性注意力记忆 | 同"记忆即参数/状态"方向 | [arXiv:2501.00663](https://arxiv.org/abs/2501.00663) |
| 本文定位 | 对比 | 本文 = "**冻结、人读、零梯度**的统计表"版条件记忆：ENGINE 差异是"表值不是学的、是语料统计，且可被 LLM 写出的代码生成"；规模差两个数量级（8GB 表 vs 27B/128B 记忆） | 本文 |

### 3.4 2026 年 WSP（LLM 读写权重）生态与"LLM 写训练代码"动向

| 项目 | 定位 | 关键事实 | 链接 |
|------|------|----------|------|
| **Sparks of Weight-Space Programming**（MIT CSAIL，2026-11-02） | WSP 概念起点 | GPT-6 Astra 读/写/修权重：从零写出胜过 PPO 1 亿步的游戏网络；修 Qwen3.5-0.8B 推理循环（0.016% 权重）→ MATH-500 7.9%→48.1%；一个月内 **>100 复现/衍生**（HF 复刻 demo、机器人、量子、脑科学） | [博客](https://rikiyat.github.io/blog/weight-space-programming/) |
| **weightspace**（PyPI 0.3.0，2026-11-03，Apache-2.0） | WSP 工具化 | read/fix/write/improve 四任务 harness；预算化前向、编辑追踪、生产预算/成本控制；Exp.8 复刻（Opus 5.5 独立验证） | [pypi.org/project/weightspace](https://pypi.org/project/weightspace/) |
| **OpenWSP**（arXiv 2611.36676，2026-11-26） | WSP 基准 | 152 任务（500 任务评测版待发）；GPT-6.1 Sol 51.0/100，最佳开源 Qwen3.8-27B 仅 7.5 → **能力尚早、门槛高** | [arXiv:2611.36676](https://browse-export.arxiv.org/abs/2611.36676) |
| **IWIBench**（arXiv 2611.08647） | WSP 基准之二 | Sparks 社区共建 | [arXiv:2611.08647](https://arxiv.org/abs/2611.08647) |
| **Interpretable WSP**（arXiv 2611.18114，2026-11-13） | 可解释 WSP | LLM agent 手写可读 transformer/脑编码模型，无反向传播 | [arXiv:2611.18114](https://arxiv.org/abs/2611.18114) |
| **Sakana AI Scientist v2**（Nature 2026-03-26） | "LLM 写训练代码"标杆 | 生成想法→读文献→写代码→并行跑实验→写论文；AI 生成论文通过 ICLR 2025 研讨会同行评审（6.33 分）；自动审稿人与人类判断一致 | [sakana.ai/ai-scientist-nature](https://sakana.ai/ai-scientist-nature/) |
| **The Agentic Scientist**（arXiv 2610.18933） | 编码 agent 编排自动化科研 | 与上同向 | [arXiv:2610.18933](https://browse-export.arxiv.org/pdf/2610.18933) |
| **Gemini 4 Neon**（model card 2026-11-18） | 本论文的"权重作者" | 论文编译器由 Gemini 4 Neon 设计——前沿模型写训练代码的工业实例 | [model card](https://deepmind.google/models/model-cards/gemini-4-neon/) |

**方向解读**：Sakana/Agentic Scientist = "LLM 写训练代码"；Sparks/OpenWSP = "LLM 直接写权重"；本文介于两者之间——**LLM 写"生成权重的编译器"**，用统计学习补足了纯推理式 WSP 无法捕捉语言规律的根本缺陷（这正是前作 Mehta et al. 明确排除"语料统计"路径的原因），属于该谱系中当前最接近可复现产业路线的一支。

---

## 四、工程经济测算

### 4.1 存储/带宽：8GB 表 vs 等价参数化模型

| 维度 | 本文 T 模型 | 参数化等价物 | 说明 |
|------|-------------|--------------|------|
| 存储构成 | 7.96 GiB 表 + ~0.2GB 网络权重（bf16） | 同字节 fp16 ≈ **4.3B 参数** dense 模型 | 若按"每字节换每参数"粗算 |
| 训练代价 | 表：CPU 编译一次（README：19 个免费云 VM map + 5.4h merge，30GB RAM VM）；网络：23.6h×1×A100 | 4B 模型按 Chinchilla 需 ~80B tokens、多卡多日 | 信息吸收成本差 1–2 个数量级 |
| 论文口径的公平比较 | PPL 46.41 vs 52.11 ≈ 网络放大 **1.5×**（Kaplan N⁻⁰·⁰⁷⁶） | 即 ≈155M 参数 dense 在 10B tokens 下的等效收益 | 这是论文自述的诚实换算，不应夸大"等效 4B" |
| 推理 FLOPs | 103M 网络级（+表查找） | 4.3B dense 的 ~40× | 同存储量下推理便宜得多，但表查找延迟未系统测 |
| 部署带宽 | 8.55GB 载荷（NVMe ~3s 加载；下载/分发 8.5GB） | 4B fp16 同样 8.5GB | 无优势；表 offload 到 CPU/磁盘的延迟是开放问题 |

### 4.2 单 GPU 训练成本（2026-12-02 云价，[GPU Economy](https://gpueconomy.com/gpu/a100-40)）

- **A100 40GB 23.6h**：最低 on-demand $0.73/h（Trooper.AI）→ **≈$17**；社区容量 $0.51/h（Vast.ai）→ ≈$12；GCP spot $0.26/h → ≈$6；市场价卡中位 $1.73/h → ≈$41。若用 A100 80GB（最低 $1.08/h）→ ≈$25。
- **表编译**：作者用免费云 CPU VM + 5.4h merge（30GB RAM VM），云费可忽略（若自费 32 vCPU 实例约 $1–2/h × 数小时，<$10）。
- **合计：< $50，单次全流程**——这正是"个人研究者级预训练"的卖点；对照组：4B 级 dense 预训练在云上通常需数百至数千美元级 GPU 费。
- 提示：论文编辑/评测用 **Kaggle 免费 T4**；[T4 云价](https://gpueconomy.com/gpu/t4)最低 $0.23/h（on-demand）、中位 $0.53/h。

### 4.3 编辑层 12ms/条的规模化成本

| 规模 | 本文编辑层（12ms/条, T4） | LoRA（175ms/条） | FT（25–28ms/条） | UltraEdit（7B，≈15ms/条） |
|------|--------------------------|------------------|------------------|---------------------------|
| 10,000 条 | **2 分钟**（GPU 费 ~$0.01） | ~29 分钟 | ~4.5 分钟 | 7B 上 20K 条 5 分钟 |
| 100 万条 | **3.3 小时**（T4 按 $0.23–0.53/h ≈ **$0.8–1.8**） | ~49 小时 | ~7–8 小时 | 稳定扩展至百万级（需 7B 级推理基础设施） |
| 质量（10k 条后） | update 99.9%、ΔPPL +0.003% | update 23.9%、ΔPPL +1386 | update 34–36%、ΔPPL +200~+527 | 终身编辑稳定（闭式更新） |

- **关键洞察**：编辑层是**唯一"边际成本≈零且质量不衰减"**的方案——写一条 12ms 且无需任何训练基础设施；FT/LoRA 便宜但 10k 条后模型报废。
- **缺口**：编辑库变大后，推理时"近 64 token 内主谓匹配 + cos≥0.93 检查"的延迟扩展论文未报告（10k 条下验证集仅触发 65 次），百万级编辑库的检索结构（如倒排/哈希加速）是工程空白。

### 4.4 与 RAG 的成本对比（数据源：[工程手册 RAG 成本章](https://raw.githubusercontent.com/Guo-astro/engineering-handbook/refs/heads/main/content/ai-eng/part-6-retrieval-augmented-generation/00-when-you-actually-need-rag.md)，2026-06 定价）

| 方案 | 单查询成本 | 一次性成本 | 适用 |
|------|-----------|-----------|------|
| 长上下文（600K tokens 全量入窗） | ~$1.51 | 0 | 静态小语料、整体综合类问题 |
| **RAG**（检索 5 chunk ≈3K tokens） | **~$0.015**（相差 100×） | 索引≈$0.012/600K tokens + 向量库 $45–50/月起 | 开放语料、频繁更新、查找类问题 |
| 本文编辑层 | **≈$0（无额外 LLM/嵌入/检索调用）**，写入 12ms/条 | 0 | **已登记事实的确定性改写**（点事实） |
| 微调 | 低 | 一次性训练费 + 重训周期 | 语料静态数年、行为/风格问题 |

- RAG 的运营成本藏在更新端：语料日更时需重嵌+索引写放大+审计日志（手册明确警告）；编辑层把"10,000 条事实更新"降为 2 分钟 T4 写入。
- **结论：编辑层与 RAG 是互补而非竞争**——编辑层负责"必须改、可枚举、要审计"的事实（价格/政策/合规），RAG 负责开放域检索；WikiBigEdit 论文同样发现"简单检索增强在大规模下反超专门编辑器"，本文编辑层恰好把"点事实"部分做到确定性极致。

---

## 五、许可与开放生态

| 项目 | 许可 | 影响 |
|------|------|------|
| 代码 wtable-lm | **MIT** | 企业可直接商用/内嵌，无 copyleft 顾虑 |
| 预训练/表数据 FineWeb-Edu | **ODC-By** | 需署名；语料源自 CommonCrawl，派生版权风险仍存（对照 SILO 的"许可纯净 datastore"路线是合规替代） |
| 编辑数据 WikiBigEdit T1 | **Apache-2.0** | 干净 |
| 论文 | **CC BY**（Preprints.org） | 开放传播 |
| **权重与 8GB 表** | **未发布**（README："not released yet, links will be added"） | **最大生态缺口**：复现者需自编译 31.8B tokens 表（CPU 密集但作者路线≈免费）；权重缺失拖慢社区验证、衍生工作与商用 PoC |

**该方向开源热度**：
- WSP 集群：Sparks 博客一个月内 >100 衍生项目；工具链已出现（`weightspace` PyPI、OpenWSP/IWIBench 基准、HF demo）——说明**下游工具市场正在形成**，本文作为"首个从零建 LM 的 WSP"处于该集群核心位。
- 相邻主线（COUNT、Engram、EngramEdit）均为 arXiv **CC BY 4.0** 开放；Meta/DeepSeek 的 memory-layer 工作则重论文轻开源（无可直接复用的生产级实现）。
- 风险提示：WSP 集群整体处于"能力展示期"（OpenWSP 上最佳开源 agent 仅 7.5/100），本文 repo 刚发布数日、stars 未成规模，热度尚属"研究圈"，未到"产业采纳"。

---

## 六、缺口说明（工程/商业落地障碍）

1. **权重未发布**：无法即取即用；复现门槛高（需 31.8B tokens 编译流水线）。
2. **编辑层功能边界**：逐字主谓匹配 → 无别名/同义/反向/多跳；自由文本几乎不触发；答案原样输出。距生产 QA 系统（EasyEdit 的 portability 维度）有明显差距。
3. **规模未验证**：单规模（103M）、单语料（FineWeb-Edu）、单编译器（Gemini 4 Neon 设计）。换领域需重编译整表；与 DeepSeek Engram 27B / Meta 128B 记忆参数的工业规模差 2 个数量级，缩放规律未知。
4. **推理无收益 + 显存矛盾**：表不改善推理、dev-9 准确率随表增大趋平；8GB 表占用 GPU 显存、offload 延迟未测（论文自列开放问题）。
5. **表写事实失败**（4.8%）与规则通道未验证：合规场景的"规则热插拔"卖点目前只有机制、没有规模证据。
6. **与主流生态未打通**：未集成 EasyEdit/vLLM/RAG 框架；无 Hugging Face 发布；未 peer-review（Preprints.org v1）。
7. **成本数据口径**：基线 B 未做数据匹配（表多"看"了 31.8B tokens），PPL 收益存在高估风险；A100/T4 价格为 2026-12-02 快照，波动大（A100-40 12 个月 +41%）。

---

## 附：关键数据来源

- 论文与项目：[Preprints.org](https://www.preprints.org/manuscript/202611.3172) ｜ [项目主页](https://weights-as-code.pages.dev/) ｜ [GitHub](https://github.com/Kim-Ai-gpu/wtable-lm) ｜ [README](https://raw.githubusercontent.com/Kim-Ai-gpu/wtable-lm/main/README.md)
- GPU 价格：[GPU Economy T4](https://gpueconomy.com/gpu/t4) ｜ [A100 40GB](https://gpueconomy.com/gpu/a100-40) ｜ [训练用例页](https://gpueconomy.com/use-cases/training)（2026-12-02 快照）
- RAG 成本：[工程手册"When you actually need RAG"](https://raw.githubusercontent.com/Guo-astro/engineering-handbook/refs/heads/main/content/ai-eng/part-6-retrieval-augmented-generation/00-when-you-actually-need-rag.md)
- 相邻论文：COUNT [arXiv:2610.20456](https://arxiv.org/abs/2610.20456) ｜ Engram [arXiv:2601.07372](https://arxiv.org/abs/2601.07372) ｜ EngramEdit [arXiv:2610.10533](https://arxiv.org/abs/2610.10533) ｜ Memory Layers [arXiv:2412.09764](https://arxiv.org/abs/2412.09764) ｜ kNN-LM [arXiv:1911.00172](https://arxiv.org/abs/1911.00172) ｜ OpenWSP [arXiv:2611.36676](https://browse-export.arxiv.org/abs/2611.36676) ｜ iWSP [arXiv:2611.18114](https://arxiv.org/abs/2611.18114)
