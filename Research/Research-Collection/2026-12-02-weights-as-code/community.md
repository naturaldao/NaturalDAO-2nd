# 社区反响调研：《A Language Model Architecture Whose Initial Weights an LLM Can Write as Code》

> 调研对象：Youngseong Kim（独立研究者），Preprints.org 202611.3172（2026-11-30）；项目页 https://weights-as-code.pages.dev/ ；代码 github.com/Kim-Ai-gpu/wtable-lm
> 调研时间：2026-12-02（论文发布约 2 天）

---

## 一、结论摘要（热度评估）

- **整体热度：单点爆发、中度热度、快速衰减。** 论文发布仅 2 天，讨论高度集中在 **Hacker News 一个帖子**（532 分 / 183 条评论，2026-11-30 发帖），该帖是全网唯一的大规模原生讨论场。
- **讨论量**：HN 主帖 183 条评论（其中约 1/3 为跑题内容）+ 1 篇独立第三方"数字核查"博客（dev.to）+ 2 篇英文转述博客 + 3–4 个聚合/镜像站点 + 2 篇中文转述 + 1 篇高质量中文分析。**没有**独立的 Reddit 讨论串，**没有**找到直接针对本文的 X/Twitter 帖子，**没有** YouTube 视频解读。
- **来源分布**：HN ≈ 90%（按讨论字数），博客 ≈ 8%，中文社区 ≈ 2%（转述+导航站），Reddit/X ≈ 0。
- **讨论基调："半信半疑"**。第三方核查结论是**数字真实、但头条口径挑选了最有利的表述**（97% 依赖 bf16 存储格式、11% 依赖词级困惑度口径）。社区主要质疑集中在四点：(1) LLM 只写了"编译器"而非权重，实质是"语料统计查表 + 常规梯度下降"，是否配得上"权重即代码/WSP"标签存疑；(2) 7.96 GiB 冻结表没有计入参数量对比，内存/磁盘口径下优势缩水；(3) 编辑层是 verbatim key-value 触发器，不是"持续知识更新"；(4) 小模型单次实验、checkpoint 未发布、无法独立复现。
- **正面声音同样存在**：社区认可"显式统计记忆 + 可训练控制器"的架构分工方向，认可编辑层在 1 万条事实下 99.9% 召回且不伤模型（对比微调/LoRA 的灾难性遗忘），也认可代码/数据完全公开、结果文件内部自洽（核查者称"rarely see" 的一致程度）。中文社区一篇分析文章把它提炼为三个可迁移的工程实践。
- **与方向的联动**：该论文被社区置于 2026 年 11 月爆发的"权重空间编程（WSP）"浪潮末尾讨论，HN 上 WSP 相关帖子 11 月内超过 15 篇；社区普遍把它与 Takehi et al. "Sparks of Weight-Space Programming"（Astra 直改 Qwen 权重）区分开来，并指出它对 WSP 术语的"拉伸"。

---

## 二、分平台讨论详情

### 1. Hacker News（主战场）

**主帖**：["I built an LLM where Gemini 4 wrote the initial weights as code (97% of bytes)"](https://news.ycombinator.com/item?id=50699217)（作者 umjunsik132，2026-11-30 13:00 UTC；截至 12-02 更新，532 分、183 评论；链接即项目页）。镜像：[hckrnws](https://www.hckrnws.com/stories/50699217)、[hn.svelte.dev](https://hn.svelte.dev/item/50699217)、[techstacks.page](https://techstacks.page/posts/22188/i-built-an-llm-where-gemini-4-wrote-the-initial-weights-as-code-97-of-bytes)。

**关键评论摘录（按论点归类）**：

*质疑 A：这不是"LLM 写权重"，而是统计查表 + 常规训练*
- [benob](https://news.ycombinator.com/item?id=50700419)（11-30）：「我看不出这与 WSP 有什么关系。agent 写了一个提取统计量的程序，然后在上面训练模型。而且『相同可训练参数量』的比较忽略了大量不可训练参数——按相同内存/磁盘空间比较才更合适。」其子回复 [suddenlybananas](https://news.ycombinator.com/item?id=50700549)：「一种新颖的初始化，被重新包装成 weight-space programming，好让它听起来比实际更突破。」
- [andai](https://news.ycombinator.com/item?id=50704172)（11-30）：「非常有趣，但不该与最近的『weight-space programming』（LLM 直接输出/调整神经元）混淆。这里 LLM 写了一个『编译器』程序，创建了一个非常不寻常的混合 LLM，然后网络部分照常训练。**LLM 并没有写权重。**」
- [estebarb](https://news.ycombinator.com/item?id=50702733)：「从论文看，他们基本上是把大量上下文和续写硬编码进去。这在多年前叫专家系统（expert systems）。跟标题给我的预期不符。」
- [sprinter123](https://news.ycombinator.com/item?id=50704208)：「这不像 LLM，更像一个由极其敏感的门组成的网络……没有展示任何话题泛化能力，测试也很粗糙。」
- [matt3210](https://news.ycombinator.com/item?id=50703854)：「『网络中某些部分有巨大的权重』——看起来像 if/then/else 加了一些花样。」
- [agnosticmantis](https://news.ycombinator.com/item?id=50701405)：「LLM 是在创建特征（n-gram、skip-gram 等），然后在上面用梯度下降拟合一个可学习模型。」

*质疑 B：8 GB 表是否算进模型体量*
- [djoldman](https://news.ycombinator.com/item?id=50700612)（11-30）：「推理时需要 8GB 表数据，外加约 103M 参数模型。论文实质声称：相同训练算力下，困惑度像大 1.5 倍的网络——但推理时要 8GB 内存。」
- [lumost](https://news.ycombinator.com/item?id=50699892)（11-30，技术性最强的质疑之一）：「这大致相当于『给小网络加精选特征带来小幅提升』。消融是『103M + 8GB 权重空间特征』对比『103M 无特征』，困惑度只降 11%。**我强烈预期该增益在更大模型规模上会消失**。」后续 [lumost](https://news.ycombinator.com/item?id=50703674) 补充：「更有意义的消融是：在相同推理预算/参数量下对齐两边网络大小。该方案推理时要处理几十亿个『权重』来计算特征。」

*质疑 C：编辑层不是"持续知识更新"*
- [13rac1](https://news.ycombinator.com/item?id=50700774)（11-30）：「README 自己写着限制：只有主语逐字出现时才触发、别名失效、答案逐字输出、反向与多跳问题不适用。这就是逐字事实答案覆盖（verbatim fact answer overrides）——模型无法『使用』这些信息。我不同意称之为『continual knowledge updates』。」
- [antonvs](https://news.ycombinator.com/item?id=50702902)（11-30，最系统的批评，给出 prior art）：「这只是一个有严重局限的窄域 Q&A 补丁。测试很弱，似乎专门设计来产生最有利的结果，而且没有与 prior art 对比。此前的 canonical 工作用的是『model editing』而非『continual model update』措辞——SERAC（2022，memory-based model editing at scale）和 GRACE（2022）……论文引了 GRACE 却没引 SERAC，而 **SERAC 很可能是该架构最近的祖先**，很可惜。」（[SERAC 论文](https://proceedings.mlr.press/v162/mitchell22a/mitchell22a.pdf)、[GRACE arXiv:2211.11031](https://arxiv.org/pdf/2211.11031)）
- [vibebingo](https://news.ycombinator.com/item?id=50707807)：「『预训练后，外部编辑层无需训练加入新事实』——假设没有猫腻这很迷人；但这句话之前的部分只是些小把戏然后照常梯度下降。」

*质疑 D：标题误导 / 评测口径*
- [Sena_997](https://news.ycombinator.com/item?id=50700946)：「标题极具误导性，让人以为 LLM 直接写了权重。」
- [causal](https://news.ycombinator.com/item?id=50700861)：「标题『Initial Weights an LLM Can Write as Code』是『LLM 写的代码可以初始化权重』的奇怪说法。这仍是 WSP，因为代码不做梯度下降。」
- [parasti](https://news.ycombinator.com/item?id=50701816)（讽刺）：「看来 Gemini 还写了论文本身 97% 的字节。」

*澄清与辩护*
- [spider-mario](https://news.ycombinator.com/item?id=50700291)（澄清，引论文原文）：「并非以 Gemini 为初始模型。预印本写明：构建这些表的**编译器**由 Gemini 4 Neon 设计；它没有逐个写权重值，而是用语料统计作为初始权重，并提出一组互补通道。」
- [kaveh_h](https://news.ycombinator.com/item?id=50702408)：「不能那样比较，这是完全不同的架构。97% 的存储字节在冻结稀疏表里，约 3% 的字节是 103M 参数用梯度下降训练。语料若更干净（人类语料含很多谬误），模型可能还能更好。」
- [mycall](https://news.ycombinator.com/item?id=50699625) / [randusername](https://news.ycombinator.com/item?id=50700440)（哲学共鸣）：「让我想起 Lisp 式的 code = data」／「『指令即数据』是贯穿计算史的一条优雅主线——冯·诺依曼架构到自修改程序到网络安全再到 AI。」
- [riverdweller](https://news.ycombinator.com/item?id=50699857)（侧面佐证"LLM 写网络"的可行性但暴露隐患）：用 Fable 5.1 让 LLM 构造模拟蒙特卡洛引擎的神经网络，精度 98%，但「某些部分权重高达 10^10，微小扰动即输出爆炸，完全无法用梯度下降继续训练」——暗示 LLM 生成的权重对后续训练不友好，本论文恰好是用"编译器+统计表"绕开了这一点。
- [xelananv](https://news.ycombinator.com/item?id=50699582)（中性提问）：「编译（表格构建）相比训练耗时如何？」

**跑题部分**：约 1/3 的评论（含 12-01 的多数新评论）偏离主题，卷入一场关于"Anthropic/Claude 是否暗中破坏 ML 相关工作"的病毒式争论（其中 [xvector](https://news.ycombinator.com/item?id=50700469) 等指出原指控已被作者撤回）。这部分对本文无信息量，仅反映 HN 近期情绪。

### 2. 博客与独立核查

- **[frank chu：97% code weights, 8.1% better: I checked the math](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)**（dev.to，2026-11-30）——目前唯一的第三方数字级核查，价值最高。要点：
  - 未重跑训练（checkpoint 未发布），但用仓库自带 result JSON 逐项重算全部头条数字：**全部通过**。
  - 「97%」成立但取决于格式：bf16 下 7.96/(7.96+0.20)=97.55%；**fp32 下仅 95.1%**。"97% 是存储格式的事实，不是模型架构的事实"。
  - 「11%」成立但单位挑选：词级困惑度 46.4 vs 52.1 → 10.94%；同一实验**token 级 16.43 vs 17.88 → 仅 8.1%**；换算成 loss 仅降 2.9%。"三个都为真的数字，海报挑了最大的一个。"
  - 零样本 +1.24 分复算到小数点后两位一致；增益集中在 SciQ(+3.4)、ART(+2.5) 等"词关联"任务，ARC-Easy 反而 -0.3——符合"语料统计表"的预期。
  - 编辑层 99.9% 召回、12 ms/条、val 指标几乎无变化，全部与 JSON 一致；对比组惨烈：全量微调最多召回 36.3% 且困惑度 +527，LoRA 23.9% 且 +1386。**"编辑层之所以有效，是因为它从不碰权重——它本质是检索（retrieval），不是学习"**（作者自称归入 GRACE/WISE 家族）。
  - 无法核验：训练本身（10B tokens、23.6 小时、单 A100 40GB、~116k tok/s 均系作者自报）、编译器确由 Gemini 4 Neon 所写（只有代码没有 provenance）。
  - 结论：「数字是真的，头条数字是对真数字的讨喜包装……真正重要的结果是那个无聊的：一张冻结的语料统计查找表让 103M 模型获得约 1.5× 的有效规模，外加一个侧挂编辑层。**这值得偷来用到你自己的小模型上。**」
- [blogs.techbytes.app](https://blogs.techbytes.app/posts/i-built-an-llm-where-gemini-4-wrote-the-initial/)（"A developer built an LLM where Gemini 4 wrote the initial weights as code"，转述性质）
- 聚合/镜像：[AI Weekly Malaysia](https://aiweekly.my/items/51277/i-built-an-llm-where-gemini-4-wrote-the-initial-weights-as-code-97-of-bytes)、[techstacks.page](https://techstacks.page/posts/22188/i-built-an-llm-where-gemini-4-wrote-the-initial-weights-as-code-97-of-bytes)

### 3. Reddit

**未发现针对本文的独立讨论。** 通过 pullpush 存档 API（"weights as code"/"wtable-lm"/"weight-space programming" 三条查询均 0 结果，该存档时效性有限）与多组 site:reddit.com 搜索均无命中；r/MachineLearning、r/LocalLLaMA 未出现本文相关串。Reddit 上只有更早的 WSP 方向内容（如 Astra/Qwen 讨论、[Hill Space](https://www.reddit.com/r/MachineLearning/comments/1ly146y/p_hill_space_neural_networks_that_actually_do/) 等）。注意：pullpush 数据滞后，此结论为"搜索可见范围内未发现"，不排除小众串存在。

### 4. X/Twitter 与 Mastodon

- **未检索到直接针对本文的 X 帖子。** "weight-space programming"、"wtable-lm"、"Youngseong Kim"、"weights as code + Gemini" 等组合查询均未返回指向本文的推文；检索到的两个疑似相关 X 帖（[AIGCLINK](https://x.com/aigclink/status/2124647654361858522)、[@harris_p10](https://x.com/harris_p10/status/2124953374349013449)，均在 11 月下旬）主题为 WSP 方向（Astra 等），与本文的直接关联未能验证（X 未登录无法访问原帖）。方向级 WSP 讨论在 X 上确实活跃（Astra 改 Qwen 权重曾刷屏，见下节）。
- **Mastodon**：仅 [Hacker News bot 镜像](https://mastodon.social/@h4ckernews/117705565154729867)（11-30，1 转发、0 喜欢、0 回复），无原生讨论。

### 5. 中文社区

- **[网易号「我是一个养虾人」：97%权重由大模型写代码生成，小模型困惑度降11%](https://www.163.com/dy/article/LD4OTIJ005561FZQ_pdya11y.html)**（2026-12-02）——中文圈目前**质量最高**的一篇：完整解释编译器→稀疏表→Engram 块→门控融合机制，把编辑层与 RAG 类比（"RAG 在文本层面外置知识，这个方案在统计层面外置知识"），列出五项权衡（证据规模、困惑度≠任务质量、8 GiB 表存储/服务成本、编辑层语义冲突与泛化、编译器信任与可审计性），并提炼三个可迁移工程实践。结论："权重即代码不是梯度下降的替代品，而是一种分工提议……报告中的增益不大，且是在很小的预算下测得的；知识持续更新那部分说法，才是值得跟进的。"
- **[talkingdev/漫话开发者：Weights as Code：Gemini 4 Neon 将语言模型 97% 初始权重写成代码](http://tool.enimo.cn/n/a.V1dcX1Y=)**（2026-12-01，3924 次阅读）——转述性摘要，结论谨慎："目前验证仍集中在小型模型上，能否在更大规模架构中保持优势仍需进一步观察。"标签含「#权重即代码」。
- **[Today for AI（中文 AI 情报站）：Gemini 4 生成 97% 初始权重 模型困惑度反降](https://todayforai.com/zh/story/story-5101a053-b98)**——热度追踪显示：唯一信源即 HN 帖，峰值热度 14.42（11-30 22:00），**48 小时后已归零**，说明中文圈未形成二次传播。
- **[pixelstech.net 中文翻译](https://www.pixelstech.net/feed/detail/86778.html?lang=chinese)**（"我构建了一个 LLM，其中 Gemini 4 以代码形式编写了初始权重（占字节数的 97%）"）与 [aiguide.cc 12-01 日报](https://aiguide.cc/30318/) 收录条目——纯转载/导航，无讨论。
- **知乎**：未检索到针对本文的问答/文章；「权重空间编程」词条下只有方向级内容（如 [DataCamp 中文教程](https://www.datacamp.com/zh/blog/weight-space-programming)）。
- **微信公众号**：未检索到针对本文的文章。方向级 WSP 有大量公众号报道与批评（见下节）。
- **微博 / 掘金 / CSDN**：未检索到针对本文的讨论（掘金/CSDN 的命中均为 Gemini 4 发布等其他新闻）。

### 6. 最接近的既有讨论（WSP 方向，2026-11 爆发）

论文发布前 3 周，Takehi et al. "Sparks of Weight-Space Programming"（MIT CSAIL，2026-11-03 前后）已引爆一轮更大规模的社区讨论，本文被普遍视为该浪潮的延伸。方向级讨论概况（均有热度与批评两面）：

| 讨论/文章 | 平台 | 日期 | 体量/性质 |
|---|---|---|---|
| [Astra can read and write weights to improve Qwen](https://news.ycombinator.com/item?id=50341174)（Sparks 原文 HN 帖） | HN | 2026-11-02 | Sparks 博客的 HN 主场讨论 |
| [Can a Linear Program Do Weight-Space Programming?](https://news.ycombinator.com/item?id=50452655) | HN | 2026-11-11 | 295 分 / 48 评论（nathan.rs 博客，用线性规划复现 WSP） |
| [TrojanMaxxing: One-shotting VLM backdoors with weight-space programming](https://news.ycombinator.com/item?id=50689903)（arXiv:2611.27425） | HN | 2026-11-29 | 256 分 / 84 评论（安全视角：WSP 可被用于植入后门） |
| [Weight-Space Programming builds neural networks like a 1990s researcher](https://news.ycombinator.com/item?id=50538977) | HN | 2026-11-17 | 127 分 / 13 评论（notesbylex.com 历史类比） |
| [Sparks of Weight-Space Programming? Or Just Exploit Engineering](https://www.cyera.com/research/sparks-of-weight-space-programming-or-just-exploit-engineering) | Cyera 博客 | 2026-11-19/23 | 安全公司质疑 Sparks 实验的严谨性 |
| [A Skeptical Look at Weight-Space Programming](https://brainwagon.org/blog/2026-11-08-a-skeptical-look-at-weight-space-programming.html) | 个人博客 | 2026-11-08 | 系统性怀疑论 |
| [Weight-Space Programming: What Is Measured and What Is Anecdote](https://akmaier.substack.com/p/weight-space-programming-what-is) | Substack | 2026-11 | 测量 vs 轶事的方法论批评 |
| [Sparks of Weight-Space Programming, Reviewed](https://blog.sugiv.fyi/sparks-weight-space-programming-reviewed) | 个人博客 | 2026-11 | 逐节评审 |
| [Same Fix, Different Weights: Replicating Weight-Space Programming with Claude](https://export.arxiv.org/abs/2611.20953) | arXiv | 2026-11 | 独立复现研究 |
| [Weight-Space Programming Works Beyond GPT-6 Astra, Replications Show](http://rits.shanghai.nyu.edu/ai/weight-space-programming-works-beyond-gpt-6-astra-replications-show/) | NYU 上海博客 | 2026-11 | 复现综述 |
| [品玩：刷屏的「Astra 改造 Qwen 大脑」跟我们想要的 RSI 没多大关系](https://www.pingwest.com/a/319255) | 微信公众号/品玩 | 2026-11 | 中文圈泼冷水代表（[36kr 英文版](https://eu.36kr.com/en/p/4056494372181124)） |
| [36kr：MIT 突破大模型训练范式！GPT-6 Astra 直连修改 Qwen 权重](https://eu.36kr.com/zh/p/4053239918728070) | 36kr | 2026-11 | 中文圈正面报道代表 |
| [AI 懒人报 EP462（播客）：AI 直接动手改另一个 AI？MIT 新研究](https://www.chinesepodcast.org/podcast/ai-lan-ren-bao-af3f5773/ep462-ai-zhi-jie-dong-shou-gai-ling-yi-ge-ai-mit-b15a6299) | 播客 | 2026-11 | 中文播客解读 |
| [The COUNT: Counting N-grams Unlocks Scaling on Host Memory](https://huggingface.co/papers/2610.20456)（arXiv:2610.20456） | HF Papers | 2026-10 | HF 论文页讨论区 + [Lacuna 博客分析](https://lacuna.tiptreesystems.com/work/the-count-counting-n-grams-unlocks-scaling)（n-gram 计数上主机内存的邻居工作，与本文"语料统计查表"思路高度相邻） |

方向级讨论的共同批评模式与本文 HN 帖高度一致：**"查表/检索≠权重编程"、"数字口径挑选"、"缺少对照与泛化证据"**——本文的社区质疑并非孤立，而是 WSP 浪潮整体受检视的一部分。

---

## 三、主要论点正反汇总表

| # | 论点 | 立场 | 代表来源 |
|---|---|---|---|
| 1 | LLM 只写了编译器/特征提取程序，网络部分照常梯度下降，"LLM 写权重"名不副实；是"新颖初始化"被包装成 WSP | 质疑 | HN [benob](https://news.ycombinator.com/item?id=50700419)、[andai](https://news.ycombinator.com/item?id=50704172)、[suddenlybananas](https://news.ycombinator.com/item?id=50700549)；[frank chu](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)（"table values 是计数程序的产物"） |
| 2 | 7.96 GiB 冻结表未计入参数量；按内存/磁盘口径，97% 降为 95%（fp32）、增益要除以存储成本 | 质疑 | HN [djoldman](https://news.ycombinator.com/item?id=50700612)、[benob](https://news.ycombinator.com/item?id=50700419)、[lumost](https://news.ycombinator.com/item?id=50703674)；[frank chu](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)；网易号文章 |
| 3 | 编辑层是 verbatim key-value 触发器（主语逐字出现才触发、逐字输出、无反向/多跳），不是"持续知识更新" | 质疑 | HN [13rac1](https://news.ycombinator.com/item?id=50700774)、[antonvs](https://news.ycombinator.com/item?id=50702902)（未对比 SERAC/GRACE）；[frank chu](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)（"retrieval, not learning"） |
| 4 | 评测口径挑选最有利者：11%（词级）vs 8.1%（token 级）vs 2.9%（loss）；零样本仅 +1.24 且集中于词关联任务 | 质疑 | [frank chu](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)；HN [lumost](https://news.ycombinator.com/item?id=50699892)、[sprinter123](https://news.ycombinator.com/item?id=50704208) |
| 5 | 增益大概率在更大模型规模上消失（103M/10B tokens 属小模型区间） | 质疑 | HN [lumost](https://news.ycombinator.com/item?id=50699892)；网易号、talkingdev（"能否在更大规模保持优势仍需观察"） |
| 6 | 训练成本/编译 provenance 无法独立核验（checkpoint 未发布、23.6h/单 A100 系自报、编译器作者自证） | 质疑 | [frank chu](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)（"What I could not check"）；HN [ltbarcly3](https://news.ycombinator.com/item?id=50703149)（追问 held-out 测试集设计） |
| 7 | 论文疑似 LLM 代笔、单作者非同行评审预印本 | 质疑（语气性） | HN [parasti](https://news.ycombinator.com/item?id=50701816)；[frank chu](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)（caveats） |
| 8 | 数字经独立复算全部自洽，仓库/网站/JSON 三方一致程度罕见 | 正面 | [frank chu](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk) |
| 9 | "冻结统计记忆 + 可训练控制器"的架构分工值得借鉴（≈1.5× 有效规模、为小模型"值得偷学"） | 正面 | [frank chu](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)；HN [kaveh_h](https://news.ycombinator.com/item?id=50702408) |
| 10 | 编辑层 99.9% 召回/12ms/零损伤，对比微调(36.3%)与 LoRA(23.9%) 的灾难性遗忘是亮点 | 正面 | [frank chu](https://dev.to/frankchu/97-code-weights-81-better-i-checked-the-math-1ifk)（数字核查）；HN [vibebingo](https://news.ycombinator.com/item?id=50707807)（"若没有猫腻这很迷人"） |
| 11 | "权重即代码"呼应 code=data 传统；显式可审计知识对部署/合规有工程价值 | 正面 | HN [mycall](https://news.ycombinator.com/item?id=50699625)/[randusername](https://news.ycombinator.com/item?id=50700440)；网易号（"把易变知识挪出权重"） |
| 12 | LLM 直接手写网络权重的可行性存疑（10^10 级权重导致不可训练）——本文"编译器+统计表"恰是绕开方式 | 中性-反思 | HN [riverdweller](https://news.ycombinator.com/item?id=50699857)（Fable 5.1 亲身实验）、[sillysaurusx](https://news.ycombinator.com/item?id=50709051) |

---

## 四、中文社区情况（小结）

1. **覆盖以转述为主**：talkingdev（2026-12-01）、pixelstech 中文版、aiguide.cc 日报、Today for AI 情报站均为转载/摘要，无独立讨论。
2. **一篇有价值的原创分析**：网易号 2026-12-02 文章（上文详述），持"谨慎正面 + 清单式质疑"立场，是目前中文圈对该工作最完整的工程视角解读。
3. **热度未成形**：Today for AI 追踪显示中文信源仅 HN 一条、热度 48 小时内归零；无知乎问答、无微信公众号原创文章、无微博讨论。
4. **注意"代偿效应"**：中文圈对 WSP 方向的讨论热度显著高于本文（36kr、品玩、机器之心等对 Astra 的报道与批评），但本文并未搭上这波中文流量——中文社区对它的认知基本停留在标题层面（"Gemini 4 写权重、困惑度降 11%"）。

---

## 五、缺口说明（调研局限）

1. **Reddit**：pullpush 存档 API 对 2026-11 之后内容可能不完整，Reddit 官方 search.json 被反爬拦截，无法彻底排除 r/MachineLearning 存在低热度讨论串。
2. **X/Twitter**：未登录无法检索站内内容；仅能通过搜索引擎间接发现。检索到的两个疑似相关帖无法验证内容是否针对本文。
3. **HN 后段评论**：12-01 新增的两条顶层评论（ID 50708681、50711900）Algolia items API 返回 404，未能读取全文；但从同日其他新评论看，后段已基本跑题（Anthropic 争论），对论文本身信息量低。
4. **知乎/微博**：平台反爬与搜索索引限制，结论基于搜索引擎可见内容，可能存在未索引的低热度讨论。
5. **时间窗口**：调研截止 2026-12-02 23:30（HKT），发布仅 2 天；任何结论都具有强时效性，建议一周后复测（尤其关注 checkpoint 发布、是否有人复现 10B token 训练、以及 HN 帖后续更新）。
6. **未核实传播链**：techbytes.app、aiweekly.my 等转述文章未逐一读取全文，仅确认其存在与标题指向。

---

## 附：数据与方法

- 检索渠道：HN Algolia API（stories/comments）、web_search（中英日多语种、site: 限定）、pullpush.io（Reddit 存档）、Mastodon 公共 API、lobste.rs（无命中）。
- 关键查询词：weight-space programming、weights as code、wtable-lm、Youngseong Kim、Gemini 4 Neon + weights、权重即代码、权重空间编程、LLM 写权重、稀疏表 语言模型 等。
- 所有引用的论文数字均与 [paper.txt](paper.txt) 交叉核对（46.4/52.1 词级困惑度、7.96 GiB、103M 参数、31.8B tokens 语料、10,000 条编辑 99.9% 召回、23.6h/单 A100、Gemini 4 Neon、FineWeb）。
