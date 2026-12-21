# 资源与案例库

## 官方资料（已检索，2026-12-14）
- [Runway Camera Terms, Prompts & Examples](https://help.runwayml.com/hc/en-us/articles/47313504791059-Camera-Terms-Prompts-Examples)：镜头术语、原始提示词与生成结果，优先学习。
- [Runway Academy Prompting Guide](https://academy.runwayml.com/guides/prompting-guide)：文生视频和图生视频的区别、迭代方法。
- [Image to Video](https://help.runwayml.com/hc/en-us/articles/48324313115155-Image-to-Video-Prompting-Guide)：动作、运镜、时序。
- [Text to Video](https://help.runwayml.com/hc/en-us/articles/42460036199443-Text-to-Video-Prompting-Guide)：视觉与动态描述。

## 前次讨论收集的第三方入口（本次未重新核验）
- [AgentCraft](https://agentcraft.dev/en/prompts/video/)：视频与提示词案例。
- [Awesome AI Video Prompts](https://github.com/uniqaiapp/awesome-ai-video-prompts)：开源提示词集合。
- [Reference-to-Video](https://opencode.terrychan.org/refvid/awesome-reference-to-video-prompts)：参考图与人物一致性。
- [NicePSD](https://www.nicepsd.com/ai/canvas/drama/guide)：中文短剧工作流。

收录案例时记录原始链接、模型版本、参考图、参数、原始 prompt、输出、授权条件。公开效果不保证复现，勿将未测试案例标为已验证。
## AI 短剧剧本与制作案例（2026-12-21）

本节汇总前次剧本调研。优先收录可阅读台本、从剧本到成片的对照案例，以及可迁移的生产方法。除明确标记待复核的链接外，本次已检查入口页面或仓库说明；未逐集阅读、未实际运行工作流，也未确认作品的发行成绩与获奖记录。

### 1. 剧本库与样章

| 资源 | 资料类型与访问条件 | 学习重点 |
| --- | --- | --- |
| [AI追光原创剧本库](https://aizhuiguang.tech/juben/) | 网站公开列出9部原创分镜剧本，覆盖多种题材 | 分集结构、对白、动作、分支叙事 |
| [我爱剧本：在售剧本目录](https://52juben.com/show/sale/) | 商业台本目录；截至页面2026-12-13更新，平台称收录65部，提供前3集试读，完整剧本与授权另行洽谈 | 商业漫剧开篇、冲突升级、集尾悬念 |
| [我爱剧本：台本与制作管线对照](https://52juben.com/show/guides/ai-manju-script-workflow-guide/) | 写法指南、试读入口与台本检测工具 | 对话台本、解说流、分镜和配音衔接 |
| [haiyu-story](https://github.com/bobosenses/haiyu-story) | GitHub 剧本模板、工作流、资源索引及示例项目 | 从选题、大纲、场次到台词和视频提示词的结构化交付 |

### 2. 优先精读的具体作品

| 作品与原文入口 | 题材 / 资料形态 | 建议拆解的问题 |
| --- | --- | --- |
| [《请勿张贴》](https://aizhuiguang.tech/juben/qingwu-zhangtie.html) | 都市奇幻，6段×30秒；提供图像、视频提示词、预告片 | 如何在短时长内呈现异常现象、通过画面递进揭示规则；如何将文字转成角色、场景和道具资产 |
| [《八零怪谈：这题我小时候做过》](https://52juben.com/show/j/as6x7x) | 规则怪谈／求生，52集，前3集免费文字试读 | 规则如何通过行动与失误显现，信息差如何制造悬念 |
| [《八零大院：我家亲戚藏不住角》](https://52juben.com/show/j/ipgzcy) | 奇幻脑洞，60集，前3集免费文字试读 | 日常人际关系怎样承载超自然设定与连续剧情 |
| [《别点那个链接》](https://github.com/bobosenses/haiyu-story) | 反诈短剧；仓库 README 指向第1集示例（选题、设定、角色、大纲、节拍、剧本、自检和19条视频提示词）；项目子页未成功打开，未逐文件核验 | 学习标准化生产文档与从台本到提示词的对应关系 |

推荐顺序：《请勿张贴》→《别点那个链接》→《八零怪谈》→《八零大院》。前三者分别适用于高概念短片、生产流程和长线规则悬疑；商业样章只宜用作结构研究，不视为已发行成片。

### 3. 分镜、成片与生产工具

| 资源 | 可参考内容 | 使用备注 |
| --- | --- | --- |
| [拓元AI公开作品与制作过程](https://tuoyuanai.com/explore) | 成片、公开剧本、图片、分镜及视频片段；示例包括《笔落敦煌》《对抗路情侣日常》 | 部分工程支持登录后复制，按单个作者公开范围与授权使用 |
| [AI漫剧生产资料库](https://github.com/icemoeee/ai-manju) | 剧本拆解、视觉资产管理、故事板模板和镜头提示词 | 检查仓库许可和源素材来源 |
| [Drama Skills](https://github.com/nongcunlige/lgc-drama-skills) | 剧本、资产、分镜、图像／视频提示词、审查流程 | 仓库标注 MIT；第三方素材与生成服务另行核查 |
| [NodeTool Storyboards](https://nodetool.ai/storyboards) | 25个约10–15秒短片及对应镜头表，含摄影、时长和导演指令 | 适合学习短镜头序列和资产连续性；平台示例不代表完整分集剧本 |
| [ScriptBreak](https://github.com/wassermanproductions/scriptbreak) | 剧本拆解、场景元素、视觉设定、镜头清单和提示词包 | 作为工作流工具参考，尚未实际测试 |
| [Runway：Creating an AI Short Film (Full Workflow)](https://www.youtube.com/watch?v=TM8hd2lnrEk) | AI短片完整制作教程 | 已核对视频页面标题，未观看完整视频 |
| [Runway + Claude：Make an AI Short Film in Claude](https://www.youtube.com/watch?v=V7YAhthJCh0) | 导演笔记、故事板、参考资产、镜头生成与剪辑 | YouTube页面未成功打开；[第三方教程索引](https://japan-ai-news.com/make-an-ai-short-film-in-claude-runway-mcp/)可交叉确认，实际视频待复核 |

### 4. 剧本阅读记录模板

每次精读至少记录下面的信息；只记录自己的分析和必要引文，不将第三方剧本全文搬入仓库。

- 作品、来源链接、作者／发布者、访问日期、资料类型、许可或授权条件：
- 类型、目标受众、时长与集数：
- 核心设定（logline）与主角目标：
- 单集开头钩子、冲突、节拍、信息释放、结尾悬念：
- 可视化表现：场景、行动、声音、道具、特效：
- AI 制作难点：人物一致性、动作连续性、同景复用、对白长度：
- 可迁移的方法与自己的改编练习（使用独立原创故事）：
- 验证状态：未读 / 已读 / 已拆镜 / 已完成生成实验：

### 5. 参考资料与制作流程的衔接

世界观设定 → 文学剧本 → 分集台本 → 视觉设定与资产 → 分镜 → 图片／视频提示词 → 成片与后期。

建议先选一篇完整短剧样本，对照剧本、分镜、提示词与实际画面；再选一篇长篇商业台本样章，逐集标记冲突和悬念；最后使用自有原创故事完成30–60秒实验，记录生成次数、耗时、返工与连续性问题。相关模板见 [制作流程与学习计划](04-workflow-and-learning.md)、[实验记录](05-experiment-log.md)。

### 6. 版权与收录边界

- 公开阅读、免费试读、开源代码和可商用剧本授权是不同概念；应以每个原始页面及上游许可证为准。
- 不上传第三方商业剧本全文、成片、资产或无明确授权素材；本节只保留链接、原创摘要及学习建议。
- 不将平台展示、在售样章或教学示例视为电影节获奖作品，也不推断已发行或已盈利。
- 访问条件和目录数量可能变化，后续复核更新时记录日期和状态。

整理：Alex（ChatGPT），2026-12-21。
