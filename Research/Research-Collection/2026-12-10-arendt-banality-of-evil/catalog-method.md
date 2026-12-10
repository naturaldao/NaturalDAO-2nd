# 仓库文件盘点与书目检索说明

检索日期为2026年12月10日。本文记录两类不同的数量：仓库中哪些文件提及该主题，以及在公开书目库中按特定题名检索找到了多少条记录。要了解某篇论文主张什么，可从[研究文献导读](research-literature.md)进入。要自行筛选论文、章节或书评，可下载[Crossref 题名索引（CSV）](crossref-title-index.csv)。

## 仓库中哪些文件值得回看？

| 位置 | 和主题的关系 | 固定版本 |
|---|---|---|
| NaturalDAO，中文理论稿第5章、第5.3节 | 作者在讨论模型行为传递时借用了“平庸之恶”一词。引用这段须注明它是项目自身的类比。要论证阿伦特的原意须另引其原著。 | [中文原段，第94行](https://github.com/naturaldao/NaturalDAO/blob/9818baf909c0d05aecf477e1a419ff0e7917b703/PoL/5.%20AI%E5%92%8C%E4%BA%BA%E7%B1%BB%E6%96%87%E6%98%8E%E7%9A%84%E6%B2%BB%E7%90%86%EF%BC%9A%E4%BB%8E%E6%81%A82%E8%AF%81%E6%98%8E%E5%88%B0%E7%88%B12%E8%AF%81%E6%98%8E.md#L94) |
| NaturalDAO，英文理论稿第5章 | 同一段类比的英文版本，可用来比较两种表述。中、英文合计一项观点。 | [英文对应段落，第68行](https://github.com/naturaldao/NaturalDAO/blob/9818baf909c0d05aecf477e1a419ff0e7917b703/PoLEn/5.%20The%20Governance%20of%20AI%20and%20Human%20Civilization.md#L68) |
| NaturalDAO-2nd，阿伦特专题的初版 README | 本次扩充前已有的中文读书材料，包含概念解释、争论和讨论问题。 | [初版专题全文](https://github.com/naturaldao/NaturalDAO-2nd/blob/521dc46e21767c41886bdbae02e0b5593e78288e/Research/Research-Collection/2026-12-10-arendt-banality-of-evil/README.md) |
| NaturalDAO-2nd，Research-Collection 的 README | 初版专题在研究总目录的登记。 | [当时的研究汇总索引](https://github.com/naturaldao/NaturalDAO-2nd/blob/521dc46e21767c41886bdbae02e0b5593e78288e/Research/Research-Collection/README.md) |
| NaturalDAO-2nd，Steward 运行包的两个 JSONL 文件 | 两个文件的第274行都指向中文第5章的同一段，源段编号为 `#44`。这是为检索生成的两个副本。引用观点时宜回到中文源文件。 | [documents.jsonl，第274行](https://github.com/naturaldao/NaturalDAO-2nd/blob/521dc46e21767c41886bdbae02e0b5593e78288e/POL2-Steward/pol2-service/packages/pol2-runtime-2026.10.21.1/documents.jsonl#L274) · [search-records.jsonl，第274行](https://github.com/naturaldao/NaturalDAO-2nd/blob/521dc46e21767c41886bdbae02e0b5593e78288e/POL2-Steward/pol2-service/packages/pol2-runtime-2026.10.21.1/search-records.jsonl#L274) |

**复查范围。** 主仓固定在 [NaturalDAO 主线提交](https://github.com/naturaldao/NaturalDAO/commit/9818baf909c0d05aecf477e1a419ff0e7917b703)。研究仓以[主线基线](https://github.com/naturaldao/NaturalDAO-2nd/commit/638710cb3c104842af0092a410104c0e43a7a035)和[专题扩充前提交](https://github.com/naturaldao/NaturalDAO-2nd/commit/521dc46e21767c41886bdbae02e0b5593e78288e)定位新增文件。先在相应提交用 `git grep` 检索 Git 跟踪的可读文本，并检查跟踪文件名，关键词包括“平庸之恶”及其繁体、“阿伦特／阿倫特”、Arendt、Eichmann、banality of evil 等。两个仓库中的翻译、目录记录和机器索引应各自归回同一个来源。

此外，对 **103份 PDF、共1,137页** 用 PyMuPDF 检索可提取正文，并对 **4个 gzip 文件**解压检索。这两项检查均无命中。未进行 OCR，因此扫描页、图像中的文字和缺少可提取文本的页面可能漏检。私人对话与未公开分支不在本次公开材料盘点范围内。

## Crossref 的259条记录怎样得到？

1. 通过 Crossref REST API 的 `/works` 端点，用 `query.title` 分别检索六组题名：`banality of evil`、`Banalität des Bösen`、`banalité du mal`、`banalidad del mal`、`平庸之恶`、`恶的平庸性`。每组提取按相关度排列的前300条候选，并加出版日期上限 `filter=until-pub-date:2026-12-10`。可对照[一个完整查询示例](https://api.crossref.org/works?query.title=banality%20of%20evil&rows=300&sort=relevance&filter=until-pub-date%3A2026-12-10)与[Crossref REST API 文档](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)。
2. 对每条记录的题名和副题名去除标记，再检查其中是否包含对应词组。拉丁字母词组按词边界匹配，折叠大小写和变音符号；中文词组同时检查简、繁体。这样可剔除 API 仅凭拆词相似度召回、题名中却找不到目标表述的结果。检索不要求整篇文章的标题与短语完全相同。
3. 按记录类型保留下面八类，排除预发布内容（`posted-content`）、数据集（`dataset`）和其他未细分条目（`other`）。最后按 DOI 去重并保留命中的查询标记。同一 DOI 被多组查询命中，只占一行。Crossref 的登记信息和相关度排序会更新，重跑时可用本次 CSV 逐 DOI 对照。

| CSV 中的记录类型 | 登记数 | CSV 中的记录类型 | 登记数 |
|---|---:|---|---:|
| 期刊条目 journal-article | 164 | 图书章节 book-chapter | 86 |
| 图书 book | 2 | 专著 monograph | 2 |
| 编著 edited-book | 2 | 工具书条目 reference-entry | 1 |
| 报告 report | 1 | 书内其他部分 book-part | 1 |

## 怎样使用这张表？

CSV 包含出版年、作者登记名、题名、出版物、记录类型、DOI 和命中查询。要找一篇可引用的研究，先看题名和出版物，再用 DOI 到出版页核对摘要、正文、文章体裁及版本。例如，1963年 Illtud Evans 在 *Blackfriars* 发表的条目在数据库中标为 `journal-article`，题名已经列出被评著作、作者和价格，应作为原著接受史中的书评阅读。[Evans 书评](https://doi.org/10.1111/j.1741-2005.1963.tb00956.x)

**259是去重后的 DOI 数。** 同名章节可能来自不同版本，带有不同 DOI。28条记录未登记作者，空值宜保留，引用前可查出版物补全。不同查询的命中可重叠，查询标签表示检索使用的词组，不能据此推定正文语言。同样，期刊条目数不能直接当作研究论文数。

精确词组筛选后，两组中文查询均未新增记录。Crossref 依赖出版方提供的元数据，未登记 DOI 的著作，以及题名以“无思”“判断”“官僚责任”等表述讨论同一问题的研究，都可能遗漏。中文研究另通过期刊或馆藏等入口人工核对，读者可从该清单补读；本次书目不用于估算中外研究产量。[中文研究文献](chinese-studies.md) · [返回专题总览](README.md)
