# 研究资料汇总

这里按研究问题收录外部论文和配套调研。专题日期对应资料的采集时间，方便后续追踪引用、复现与代码发布情况。

## 2026-12-15 · “无审查”模型少拒答，代价在哪里？

[阅读报告](2026-12-15-inkling-refusal/README.md) · [互动阅读版](2026-12-15-inkling-refusal/report.html) · [复算数据与证据笔记](2026-12-15-inkling-refusal/evidence/)

以 Inkling 2 Mini 为例，比较拒答措辞、任务完成和心理求助回应，复算 13 对模型的能力变化与 24 组心理对话结果。报告使用 AI 辅助整理的公开评测与论文汇总数据，未重跑模型。中文配对测试为待验证方案。

## 2026-12-12 · 无审查大模型是怎样训练出来的？

[阅读完整调查《无审查大模型是怎样训练出来的》](2026-12-12-qwen-refusal/README.md)。以千问为重点，对照 Llama、Mistral、DeepSeek 与开放训练社区，沿数据源、预训练、SFT、偏好与强化学习、蒸馏、隐藏空间、发布和部署核查双向干预。含训练配方、换料实验、16 个固定模型版本及 PoL2 对照方案。

## 2026-12-10 · 汉娜·阿伦特所说的“平庸之恶”指什么？

[阅读专题材料](2026-12-10-arendt-banality-of-evil/README.md)。从艾希曼案出发，梳理阿伦特原作、法庭档案、中外研究及历史案例。专题附[原始资料](2026-12-10-arendt-banality-of-evil/primary-sources.md)、[案例比较](2026-12-10-arendt-banality-of-evil/cases.md)和[可筛选的 DOI 书目](2026-12-10-arendt-banality-of-evil/crossref-title-index.csv)。材料由 AI 辅助整理。

## 2026-12-02 · 语言模型的初始权重能由程序生成吗？

Youngseong Kim 在预印本 *A Language Model Architecture Whose Initial Weights an LLM Can Write as Code* 中，让大语言模型编写一个编译器，将语料中的统计量写入冻结表，再训练一个读取这些表的 Transformer。论文另设编辑层，用于在训练后更新个别事实。[论文原文（PDF）](2026-12-02-weights-as-code/paper-original.pdf) · [预印本 v1](https://doi.org/10.20944/preprints202611.3172.v1)

| 想了解的问题 | 阅读入口 |
|---|---|
| 论文做了什么，哪些结论仍待验证？ | [调研总报告](2026-12-02-weights-as-code/README.md) |
| 冻结统计表、权重空间编程与已有知识编辑方法有何联系？ | [技术谱系与术语表](2026-12-02-weights-as-code/lineage.md) |
| 当时公开了哪些代码与权重，有人独立复现吗？ | [引用、复现与发布时间线](2026-12-02-weights-as-code/followups.md) · [作者代码仓库](https://github.com/Kim-Ai-gpu/wtable-lm) |
| 社区如何解读“97%”与“11%”这两个数字？ | [社区讨论与争议](2026-12-02-weights-as-code/community.md) |
| 冻结表的存储开销和编辑层的使用条件是什么？ | [应用场景与工程成本](2026-12-02-weights-as-code/market.md) |
| 如何定位论文里的表格、指标和实验条件？ | [可检索全文](2026-12-02-weights-as-code/paper.txt) · [原版 PDF](2026-12-02-weights-as-code/paper-original.pdf) |

**引用时请保留指标口径。** 论文中的 97% 指冻结表占模型存储字节的比例。11% 指在留出的 FineWeb-Edu 文档上，相对于可训练参数量相当的无表模型，词级困惑度从 52.1 降至 46.4。比较两种模型的资源需求时，还需计入 7.96 GiB 冻结表。[论文表 2](2026-12-02-weights-as-code/paper-original.pdf)

**材料状态。** 实验数字来自作者的预印本。五份中文报告是 AI 辅助调研，引用数、仓库热度和复现状态均按 2026 年 12 月 2 日的检索范围理解。此次归档未重跑实验。论文按原文所示的 Creative Commons CC BY 许可收录。[原资料包清单](2026-12-02-weights-as-code/打包说明.txt)
