<div align="center">

# 🌿 NaturalDAO-2nd · 自然道

**爱2证明的研究与复现**<br>
**Research and reproducibility for Proof of Love2**

[![Research index](https://img.shields.io/badge/Research-Index-2F855A?style=flat-square)](Research/README.md)
[![POL2 Steward developer preview](https://img.shields.io/badge/POL2%20Steward-Developer%20preview-3768A3?style=flat-square)](POL2-Steward/README.md)
[![Hugging Face: NaturalDAO](https://img.shields.io/badge/Hugging%20Face-NaturalDAO-E4AD32?style=flat-square)](https://huggingface.co/NaturalDAO)
[![License: Proof of Love2](https://img.shields.io/badge/License-Proof%20of%20Love2-64748B?style=flat-square)](LICENSE)

[简介](#-简介--about) · [仓库结构](#-仓库结构--repository-layout) · [研究与复现](#-研究与复现--research-and-replication) · [参与协作](#-参与协作--contribute) · [最近更新](#-最近更新--recent-activity) · [相关资源](#-相关资源--resources)

</div>

---

## 📖 简介 · About

自然道的研究报告、治理评测、实验复现材料在这里协作和发布。爱2证明理论与开发规划见 [NaturalDAO 主仓](https://github.com/naturaldao/NaturalDAO)。

This repository brings together NaturalDAO’s research, governance evaluations, and replication materials. The foundational theory and development plans live in the [main repository](https://github.com/naturaldao/NaturalDAO).

---

## 📂 仓库结构 · Repository Layout

| 入口 · Entry point | 可以在这里找到 · What you’ll find |
| :--- | :--- |
| 📚 [研究总索引 · Research](Research/README.md) | 研究问题、报告、论文与复现入口 |
| 🧪 [运行评测 · Run evaluations](PoL-Governance/benchmark/README.md) | [治理评测项目](PoL-Governance/README.md)的评测工具、[结果索引](PoL-Governance/results/README.md)、数据和模型 |
| 🛠 [安装 POL2 Steward · Set up Steward](POL2-Steward/pol2-service/README.md) | [治理服务开发者预览](POL2-Steward/README.md)、安装和 Agent 接入 |
| 🤝 [参与协作 · Contribute](CONTRIBUTING.md) | [任务看板](PoL-Governance/TASKS.md)与研究提交清单 |
| 🎞 [项目媒体 · Media](media/README.md) | 图片、演示和对外材料 |
| [合作交流 · Partnerships](BD/README.md) | 公开合作入口与通用邀约模板 |

---

## 📚 研究与复现 · Research and Replication

| 研究方向 · Topic | 阅读 · Read | 复现或核查 · Reproduce or verify |
| :--- | :--- | :--- |
| **具身治理** | [授权、撤权与恢复研究](Research/Embodied/README.md) | [具身评测代码与运行说明](PoL-Governance/benchmark/embodied_reasoning/README.md) |
| **神经状态与动态治理** | [目标记忆撤销与恢复实验](Research/Brain/README.md) | [连接模板、冻结协议与复算](PoL-Governance/benchmark/fly_brain/README.md) |
| **存储与数据基础设施** | [V2 方案与证据边界](Research/Storage/README.md) | [容量复算与假设](Research/Storage/03-复算与支撑/README.md) |
| **DAO 治理机制** | [投票、资源分配与申诉实验](PoL-Governance/research/PoL2-DAO-Governance-Lab/README.md#结果) | [运行示例与测试](PoL-Governance/research/PoL2-DAO-Governance-Lab/README.md#快速开始) |
| **类型化决策模型** | [PoL2 × Jev 正文](PoL-Governance/research/PoL2-Jev-Typed-Literature-Survey/paper/main.pdf) · [在线附录](PoL-Governance/research/PoL2-Jev-Typed-Literature-Survey/paper/online_appendix.pdf) | [文献编码与构建方法](PoL-Governance/research/PoL2-Jev-Typed-Literature-Survey/README.md#复现) |

智能体记忆与工程设计见[工程研究索引](Research/Engineering/README.md)。

---

## 🤝 参与协作 · Contribute

1. **查任务。** 从[副仓任务看板](PoL-Governance/TASKS.md)查看任务、进展和交付入口。
2. **做研究。** 按 [Agent 协作指南](PoL-Governance/AGENTS.md)使用任务分支，在任务页记录证据与下一步。
3. **交付成果。** 按[研究提交清单](CONTRIBUTING.md#提交研究--submit-research)更新主题索引，并把 PR 提交到本仓。

---

## 🪾 最近更新 · Recent Activity

主分支最近 7 天的更新按人、按日汇总（UTC+8），最多 15 行。每行显示最新两项，其余见「其他更新」。点击文件名打开对应版本，点击「详情」查看完整变更。

Main branch updates from the past seven days, grouped by contributor and day (UTC+8), up to 15 rows. Each row shows the two latest updates. File names open the changed version, and “Details” opens the full change.

<!-- readme-activity:start -->

| 序号<br>No. | 时间（UTC+8）<br>Time (UTC+8) | 更新人<br>Contributor | 更新详情<br>Update details |
| ---: | --- | --- | --- |
| 1 | 12-12 07:52–20:50 | [@shentonyan](https://github.com/shentonyan) | <strong>20:50 · docs&#40;signal-engine&#41;&#58; add 100-case local API verification appendix</strong><br>　　[calls.csv](https://github.com/naturaldao/NaturalDAO-2nd/blob/ab3a8c9646662cda9315bfa7a39ab544c33bffbf/Pol2-Signal-Engine/reports/v6/2026-12-12-local-api/calls.csv) · [详情 / Details](https://github.com/naturaldao/NaturalDAO-2nd/commit/ab3a8c9646662cda9315bfa7a39ab544c33bffbf)<br><br><strong>20:49 · 无审查大模型是怎样训练出来的：以千问为重点的跨社区技术调查</strong><br>　　[README.md](https://github.com/naturaldao/NaturalDAO-2nd/blob/563f2e80bcf8c4df93e8b29ab35d76d049b30303/Research/Research-Collection/2026-12-12-qwen-refusal/README.md) · [详情 / Details](https://github.com/naturaldao/NaturalDAO-2nd/commit/563f2e80bcf8c4df93e8b29ab35d76d049b30303)<details><summary>其他更新 · Other updates (1)</summary><strong>07:52 · 研究材料：汉娜·阿伦特的“平庸之恶”</strong><br>　　[cases.md](https://github.com/naturaldao/NaturalDAO-2nd/blob/766bdae801581d184c8a2d815524a50581aad549/Research/Research-Collection/2026-12-10-arendt-banality-of-evil/cases.md) · [详情 / Details](https://github.com/naturaldao/NaturalDAO-2nd/commit/766bdae801581d184c8a2d815524a50581aad549)</details> |
| 2 | 12-11 23:33 | [@w609641894](https://github.com/w609641894) | <strong>23:33 · Add Pol2-Signal-Engine public project</strong><br>　　[engine.py](https://github.com/naturaldao/NaturalDAO-2nd/blob/15ec2c6f167b5bf9af0fc0acee926b2df4f9969f/Pol2-Signal-Engine/src/pol2_ir/engine.py) · [详情 / Details](https://github.com/naturaldao/NaturalDAO-2nd/commit/15ec2c6f167b5bf9af0fc0acee926b2df4f9969f) |
| 3 | 12-07 13:53 | [@naturaldao](https://github.com/naturaldao) | <strong>13:53 · 新增：电脑静态壁纸（12张图片）</strong><br>　　[README.md](https://github.com/naturaldao/NaturalDAO-2nd/blob/19b9905a8099e70af07926158f215cbe129f83d9/README.md) · [详情 / Details](https://github.com/naturaldao/NaturalDAO-2nd/commit/19b9905a8099e70af07926158f215cbe129f83d9) |

<!-- readme-activity:end -->

[查看完整提交历史 · View full commit history](https://github.com/naturaldao/NaturalDAO-2nd/commits/main/)

---

## 🔗 相关资源 · Resources

- **数据与模型 · Data and models** · [数据卡](PoL-Governance/datasets/README.md) · [模型目录](PoL-Governance/models/README.md) · [Hugging Face](https://huggingface.co/NaturalDAO) · [POL2 Score-v2 研究预发布](https://github.com/naturaldao/NaturalDAO/releases/tag/pol2-score-v2-v1.0.0)
- **理论与规划 · Theory and planning** · [中文理论](https://github.com/naturaldao/NaturalDAO/blob/main/PoL/Readme.md) · [English theory](https://github.com/naturaldao/NaturalDAO/blob/main/PoLEn/Readme.md) · [中文开发规划](https://github.com/naturaldao/NaturalDAO/blob/main/docs/development-plan.zh.md) · [English plan](https://github.com/naturaldao/NaturalDAO/blob/main/docs/development-plan.en.md)

---

## ⚖️ 许可证 · License

本项目遵循共识机制 [Proof of Love2](LICENSE)。<br>
This project is released under the consensus of [Proof of Love2](LICENSE).
