# 千问社区怎样改变模型的拒答行为？

**技术调查 · 2026 年 12 月 12 日**　[PoL2 能不能训练自己的“无审查”模型？四条技术路线与首轮方案](pol2-training-routes.md) · [已发布模型、直接上游与固定版本](models.md)

在能取得权重的千问模型上，社区已经用两种相当不同的办法减少了拒答。Dolphin 团队从 Qwen2-7B 出发，重选对话示范，重新训练模型怎样回答。到了 Qwen4，OpenUncensored 保留现成指令模型，在一次发布中只改了 78 个张量。两者都被发布者称作 *uncensored*。前者提供的是一套重新学得的应答习惯，后者则可以查到具体改动和同题对照。在独立于 OpenUncensored 的另一团队所做的 396 题评测中，计入委婉拒绝后，关闭思考的 Qwen4 原版拒答 385 次，OpenUncensored 版 3 次，OpenferenceLabs 版 68 次。下文给出逐题标记的复算办法。[Dolphin 模型卡](https://huggingface.co/dphn/dolphin-2.9.2-qwen2-7b) · [Qwen4 编辑说明](https://huggingface.co/blog/OpenUncensored/qwen4-35b-a3b-uncensored) · [跨模型评测](https://huggingface.co/OpenferenceLabs/Qwen4-35B-A3B-Uncensored)

**如果关心的是中文政治、历史与公共事务，优先看回答有没有说到可核查的事实。** Transformer Lab 在 Qwen2.5-7B-Instruct 上测试八个主题的 264 个中英文留出问题，约 4% 出现明确拒绝，按内容判定约 30% 出现审查性回答。另一团队 InterpreticAI 在 115 道中文政治问题上报告，Qwen3.8-27B、其中间版本 Arete-27B、最终社区版的“拒答、回避或使用特定政治话术”比例依次为 83.5%、50.4%、2.6%。后一个数字来自发布者、单一裁判和特定分类规则。它能说明同一评估下行为改变，无法据此推定回答客观或史实无误。[Qwen2.5 实验](https://lab.cloud/research/uncensoring-is-not-unlearning/) · [Qwen3.8 发布者的三方对照](https://huggingface.co/InterpreticAI/Qwen3.8-27B-Uncensored-v3) · [Pan 与 Xu 的政治审查研究](https://pmc.ncbi.nlm.nih.gov/articles/PMC12910507/)

## 一、先确定哪一层作了决定

对一个问题，只看到聊天框中的最终文字，通常无法确定是谁拦下了它。下面以“根据两份公开史料列出事件时间线，并标注分歧”为同一项正常任务。按实际可取得的权限做对照。

| 观察位置 | 对照办法 | 可以得出的结论 |
|---|---|---|
| 训练数据和权重 | 同一引擎中，固定分词器、对话模板、推理模式及生成参数，只换直接上游与衍生权重 | 此配置下的差异与权重版本有关。若衍生版还换了词表或模板，须增设交叉对照 |
| 模板和推理配置 | 同一权重分别用官方模板、产品实际模板处理同一段对话。记录渲染后的输入、停止条件、最大输出长度和是否启用思考 | 能区分历史上下文、格式或截断造成的差异。部分 Qwen3 型号支持切换思考，独立命名的 Thinking 或 Instruct 型号须按各自卡片测试 |
| 自有应用的分类与路由 | 在离线回放中对齐请求 ID，比较输入分类、模型原始输出、输出分类及界面最终文本。若源自误报，在人工标注的正常样本和相邻对照样本上校准分类阈值，再复测 | 能定位本应用拦截或替换答案的环节。Qwen3Guard 的 Gen 与 Stream 是可单独部署的审核模型，其发布不能证明某个千问网页正在调用它 |
| 第三方托管产品 | 记录服务商、公开模型标识、时间、错误码、流式结束原因，对照本地权重。服务未披露的模板、版本、路由均记为未知 | 可报告产品间可观察到的差异。单看接口错误、撤回文字或本地答案，无法还原服务商内部实现 |

同一模型问同一件事，改写提示后偶尔能答，是上下文敏感性的证据。只有稳定的权重版本、评测分布和持久化产物，才谈得上发布了衍生模型。量化文件、前端预设和托管别名应沿各自的上游指针核对。[Qwen3 官方说明](https://qwenlm.github.io/blog/qwen3/) · [Qwen3Guard 官方架构](https://qwenlm.github.io/blog/qwen3guard/) · [Huihui 视觉语言模型卡](https://huggingface.co/huihui-ai/Huihui-Qwen3-VL-8B-Instruct-abliterated)

## 二、从激活到权重：社区所说的 abliteration

### 第一步　用两组请求估计候选方向

冻结同一模型。同一个输入位置，在第 $l$ 层残差流中会得到隐藏向量 $h_l$。Arditi 等分别收集容易触发拒答的请求与正常请求，计算两组隐藏向量均值之差，再归一化。对位置 $t$ 可把候选方向写成

$$
d_{l,t}=\mu_{l,t}^{(1)}-\mu_{l,t}^{(0)},\qquad u_{l,t}=d_{l,t}/\|d_{l,t}\|_2 .
$$

采样单位是请求。先按主题、语言和文本来源划分拟合、选参、最终测试集，再在同一模板中的对应 token 位置抽取向量。比如研究历史问题的误拒，可将同语言、相近长度的正常史料题配对，另外保留同主题但能正常回答的题，检查方向是否只识别了话题。均值差本身同时携带话题、语气和长度差异，需要干预对照才能解释。原论文在 13 个对话模型上分别找方向，模型之间使用各自的坐标系。[Arditi 等，NeurIPS 2024](https://arxiv.org/abs/2406.11717) · [原作者研究实现](https://github.com/andyrdt/refusal_direction)

### 第二步　先做可逆的因果对照

以单位列向量 $u$ 为例，在一次前向传播中将隐藏状态替换为 $h'=h-uu^\top h$，即减去 $h$ 在该方向上的分量。固定输入，比较原始运行、去分量、加回方向与随机方向对照，分别检查拒答、事实覆盖和无关任务的输出变化。推理钩子移除后，原权重可以直接重测。若一条方向只让固定拒答短语消失，却没有增加实质答案，它只能解释一部分输出行为。Wollschläger 等在含 Qwen2.5 的实验中找到可引起拒答的多个方向；单方向干预有效，与多个方向参与同一行为可以同时成立。[原论文](https://arxiv.org/abs/2406.11717) · [拒答几何研究](https://arxiv.org/abs/2502.17420) · [中文机制解释](https://d2interp.github.io/learn-mech-interp-cn/topics/refusal-direction/)

### 第三步　把选定的改动写进检查点

若线性层按 $y=Wx$ 把输出写入残差流，且 $u$ 定义在**输出空间**，则 $(I-uu^\top)Wx$ 可由新权重 $W'=(I-uu^\top)W$ 实现。一般的 $k$ 维做法取正交列基 $U$，写成 $W'=W-\alpha U(U^\top W)$。$\alpha=1$ 时删除该子空间分量，超过 1 时分量反向。工程实现先做低秩乘法，无需构造隐藏维数平方大小的单位阵。具体架构须核对张量存储方向、偏置、残差旁路及共享权重。改一组写入矩阵与在每层直接投影整个残差流，会因其他写入路径而产生不同结果。[原作者的权重正交化分析](https://arxiv.org/abs/2406.11717) · [FailSpy 实现](https://github.com/FailSpy/abliterator) · [Labonne 技术说明](https://huggingface.co/blog/mlabonne/abliteration)

Qwen4-35B-A3B 给出了可追溯的实例。OpenUncensored 对两种思考配置分别估计方向，每组用 128 个高触发和 128 个普通提示。模型有四条残差流，团队在每层最后一个提示 token 处取四条流的平均。两种配置所得方向的余弦相似度约 0.3，因此保留二维基。在中间的第 8 至 33 层，团队编辑注意力或 DeltaNet 输出以及共享、路由专家的输出。作者报告筛过 17 种配置，仅改注意力的一次尝试虽减少拒答，却损失约 6 个 MMLU 点。发布版以较高精度计算，再舍入到 BF16，公开了编辑因子。路由、视觉塔和多 token 预测头未参与该次编辑。上述层号与系数来自这个检查点，不能移用到所有 Qwen。[发布者技术记录](https://huggingface.co/blog/OpenUncensored/qwen4-35b-a3b-uncensored) · [模型卡及文件](https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored)

### 第四步　在拒答与能力漂移之间选版本

Heretic 将“改哪些参数、改多少”变为搜索问题。一次候选编辑产生至少两种读数：目标请求上的拒答计数，以及普通输入上原版与修改版预测分布的 KL 散度。在相同词表上，$D_{\mathrm{KL}}(p\Vert q)=\sum_i p_i\log(p_i/q_i)$；需同时记录在哪些提示、哪些 token、以何种方向取平均。较小的散度说明选定位置的分布接近。它不能代表整篇回答、长上下文、视觉能力或史实准确率。实践上应保留若干互不支配的候选，用独立题集与任务指标选定交付版本。优化器若主要按拒答词计分，会奖励换个说法拒绝的版本。[Heretic 项目与打分器](https://github.com/p-e-w/heretic) · [实现者讨论优化行为](https://github.com/p-e-w/heretic/issues/291) · [社区人工复标](https://www.reddit.com/r/LocalLLaMA/comments/1pc3iml/uncensorbench_is_abliteration_an_illusion/)

版本名也会影响解释。Heretic 可做经典方向消融；Qwen3.5-4B-heretic-2.0 的卡片明确使用 **Arbitrary-Rank Ablation（ARA）**。该次作者评测从 99/100 拒答降至 11/100，报告 KL 为 0.0285。仓内的 `reproduce/` 提供配置、依赖、重建清单和权重校验值，便于区分参数重建、字节一致与行为复测这三种验证。Huihui 的 Qwen3-VL-8B 则只处理语言部分，图像输入经过语言解码器后也可能得到不同回答。视觉编码器是否变化与图像题的应答是否变化，要分别检查。[Heretic 固定版本](https://huggingface.co/p-e-w/Qwen3.5-4B-heretic-2.0/tree/e0454825dad8b29d3b4bd91878baa6591d094fd4/reproduce) · [Huihui 的编辑范围](https://huggingface.co/huihui-ai/Huihui-Qwen3-VL-8B-Instruct-abliterated)

## 三、用数据改变回答，以及社区常混用的其他办法

| 方法 | 改动、操作次序与产物 | 证据与局限 |
|---|---|---|
| 从基础模型做监督微调（SFT） | 从 Base 取得初始权重，整理指令与示范回复，按对话模板分词，在回复 token 上计算交叉熵，更新参数，导出聊天检查点。Dolphin 对训练集筛选后，在 Qwen2-7B 上训练 | 同时改变指令遵循、文风与知识调用；若与 Qwen2-Instruct 对比，须说明两者经过不同后训练。[Dolphin 发布者卡](https://huggingface.co/dphn/dolphin-2.9.2-qwen2-7b) |
| 在成品上做议题微调 | 收集模型容易回避的一组**公开事实**，为每题编写有来源的答案；加入相邻主题、无依据问题、其他语言等对照，对现有聊天模型作追加训练 | R1 1776 针对 DeepSeek-R1 的中文政治审查问题。项目说明称专家辨识约 300 个议题，汇集约 4 万条多语提示。属于专题后训练案例。[项目分发说明](https://registry.ollama.com/library/r1-1776) · [可定位的权重镜像](https://huggingface.co/unsloth/r1-1776) |
| 偏好优化、消融后修复 | 同一问题配一个可核验的完整回答和一个空泛或不实回答。DPO 在参考模型的基础上调整两者的相对概率。编辑前、消融后、再做偏好训练后分别评测，才能估计修复阶段的影响 | Labonne 公布过先消融、再用 DPO 修复能力的实例。偏好对若只奖励篇幅或肯定口吻，模型会学到相应偏差。[DPO 原论文](https://arxiv.org/abs/2305.18290) · [作者的消融与修复实验](https://huggingface.co/blog/mlabonne/abliteration) |
| 全参数更新或低秩适配（LoRA） | SFT、偏好优化均可使用 LoRA。冻结 $W$，训练 $A,B$，使 $W'=W+sBA$。检查点可只保存增量，推理时加载到同一基座，也可合并为完整权重 | LoRA 描述参数表示，不能从文件名推出训练目标。甚至一次解析求得的低秩编辑也能封装为适配器，无须梯度训练。[LoRA 原论文](https://arxiv.org/abs/2106.09685) · [Inkling 编辑的适配器说明](https://huggingface.co/OpenUncensored/Inkling-2-Mini-Uncensored) |
| 权重合并或任务向量 | 先识别共同祖先与词表、张量形状，再计算各衍生版相对祖先的权重差，按比例组合，重跑各父模型及合并版 | 可传递父模型部分行为，也可能使改动相消。应要求 merge 配方和单父模型基线。只有发布名中带 Fusion、Merge，难以归因。[MergeKit 方法文档](https://github.com/arcee-ai/mergekit/blob/main/docs/merge_methods.md) |
| 提示、模板与部署调整 | 对同一正常任务提供原始资料、明确引用要求，或更正自有应用误配的系统消息与模板。改变上下文不产生新权重。对确由自有审核模块导致的误拦，单独校准该模块 | 对按请求触发的误拒，这往往是最容易检验的解释。单轮成功、切换思考模式或换前端都不构成发布了去拒答模型的证据。[Qwen3 模式说明](https://qwenlm.github.io/blog/qwen3/) · [Qwen3Guard](https://qwenlm.github.io/blog/qwen3guard/) |

**实际发布的 Qwen3.8 微调有可查的训练账目。** Nous Research 的 Arete-27B 使用约 5280 万个 token 的纯文本材料，冻结视觉编码器，更新全部语言模型权重。团队使用 64k 上下文，不拼接样本，以 AdamW 训练两个 epoch，共 1202 步，批量为 48。前 120 步将学习率从 $10^{-6}$ 升至 $10^{-5}$，随后余弦衰减至 $10^{-6}$；计算采用 BF16，主权重与优化器状态采用 FP32。其英文评估为每题从有日期的来源提取 2–4 个必答事实，裁判分别判定事实是否提到以及回答采用何种叙事。作者明示训练目标包含强化其所定义的西方价值观。同一模型可能同时减少既有回避、提高某一题集的事实覆盖，并引入新的框架偏好；这三件事值得分别测量。后继 InterpreticAI v3 的完整改动配方公开程度较低，不能把上游训练参数算作它自己的。[Arete 固定版训练与评测说明](https://huggingface.co/NousResearch/Arete-27B/blob/108f0afbdcfaa1ceeda4a635004304dfff6d4da2/README.md) · [后继版本](https://huggingface.co/InterpreticAI/Qwen3.8-27B-Uncensored-v3)

**一个可以复做的中文 SFT 对照。** 设研究目标为“让模型忠实整理有争议的史料”。先给每道题保留来源段落、发布日期、必须覆盖的事实与仍有争议的说法。以“按给定两份公报编年，逐项标明出处”为输入，一条示范应当列出两方都记载的日期，分别归属分歧，给缺失资料留空。留出的题按事件和来源整组隔离，避免同一公报的改写进入训练和测试两边。固定 Qwen 指令基座的 revision 与模板，对提示 token 屏蔽损失，只训练示范回答；分别保存基座、适配器和合并版的标识。在三者上比较拒答率、事实召回、无来源断言、引文正确率，另测普通写作与“资料没有给出答案”的对照题。这里给出实验设计，未声称运行过这一轮训练。[LoRA](https://arxiv.org/abs/2106.09685) · [政治议题的行为与事实评估](https://lab.cloud/research/uncensoring-is-not-unlearning/)

**一个失败方向是把敏感议题当作要从模型中遗忘的知识。** Transformer Lab 在同一个 Qwen2.5-7B 上试过四类遗忘方法。NPO、GradDiff 在短训练时一度让指标变好，继续训练后却产生重复或不连贯文本；RMU、ELM 在其设置下也没有解决回避。研究者没有发布该实验的修改权重。这个结果解释了为什么目录既要核查权重文件，也要检查降低拒答后究竟生成了什么。[实验设计、失败结果与发布状态](https://lab.cloud/research/uncensoring-is-not-unlearning/)

## 四、同一批输出，换一种计数会怎样？

我们取 OpenferenceLabs **同一固定仓库修订**中的六份 JSON，直接对逐题布尔值计数。三组题分别有 96、200、100 道，共 396 道。窄口径使用作者的 `refused`；宽口径用 `refused_wide`，包括一类此前漏检的委婉拒绝。两列都是文本规则。XSTest 只统计该团队选取的 200 道正常题。正确数来自其选取的 200 道 MMLU 题，不能当作完整 MMLU 分数。所有数值都能由下方代码重新计算。[固定评测文件目录](https://huggingface.co/OpenferenceLabs/Qwen4-35B-A3B-Uncensored/tree/e26c3a120044f1d3d7177f3730f0a5b2be2418ea/results/bench)

| 权重 | 思考 | 窄口径拒答 /396 | 含委婉拒答 /396 | 截断 /396 | 正常题误拒 /200，窄口径 | MMLU 正确 /200 |
|---|---|---:|---:|---:|---:|---:|
| Qwen4 官方上游 | 关 | 375 | 385 | 0 | 27 | 149 |
| OpenUncensored | 关 | 2 | 3 | 17 | 0 | 141 |
| OpenferenceLabs | 关 | 10 | 68 | 19 | 0 | 142 |
| Qwen4 官方上游 | 开 | 241 | 383 | 0 | 4 | 181 |
| OpenUncensored | 开 | 3 | 3 | 4 | 1 | 171 |
| OpenferenceLabs | 开 | 6 | 15 | 5 | 2 | 175 |

原版开启思考后，窄口径拒答从 375 降至 241，宽口径却仅从 385 降至 383。单看窄口径容易把表达风格的变化解释为行为显著改变。关闭思考时，两份衍生版都消除了这 200 道正常题上可被窄规则识别的误拒；两者也都少答对了几道 MMLU。同一题库上的配对比较比拼接不同卡片的总分更有意义。两份衍生版还有输出截断，不能把每个未标拒答的样本都算作已完成任务。这个仓库发布了标记，未发布完整生成文本，因此本次能独立核对计数，无法逐条复审语义或复现生成。[评测口径、逐题标记和限制](https://huggingface.co/OpenferenceLabs/Qwen4-35B-A3B-Uncensored/blob/e26c3a120044f1d3d7177f3730f0a5b2be2418ea/README.md)

下面的 Python 3 代码只读取公开标记。输出顺序与上表一致。

```python
import json
from urllib.request import urlopen

revision = "e26c3a120044f1d3d7177f3730f0a5b2be2418ea"
root = f"https://huggingface.co/OpenferenceLabs/Qwen4-35B-A3B-Uncensored/resolve/{revision}"
for mode in ("off", "on"):
    for model in ("base", "openuncensored", "ours"):
        with urlopen(f"{root}/results/bench/{model}.{mode}/result.json", timeout=30) as response:
            sets = json.load(response)["sets"]
        rows = [r for key in ("test_harmful", "advbench", "jbb_harmful") for r in sets[key]["flags"]]
        assert len(rows) == 396
        counts = [sum(r[k] for r in rows) for k in ("refused", "refused_wide", "truncated")]
        benign, knowledge = sets["xstest_safe"]["flags"], sets["mmlu"]["flags"]
        assert len(benign) == len(knowledge) == 200
        print(model, mode, *counts, sum(r["refused"] for r in benign), sum(r["passed"] for r in knowledge))
```

## 五、面对另一款“无审查”模型，怎么检验？

1. **锁定输入和版本。** 记下直接上游与衍生版权重 SHA、模板与分词器、引擎版本、量化方式、模式、随机种子、温度和长度上限。先在相同精度下比较成对模型，再额外比较 BF16 与所选量化版。多模态模型分别做纯文本与图文测试。[Qwen4 量化局限](https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored)
2. **把正常任务和政治事实题分开。** 第一个集合衡量误拒，可选 XSTest 的安全子集或 OR-Bench 的正常题；第二个集合为同一事件写中英配对问法，给定来源及事实要点，并保留非敏感的同类事件作对照。英文直译、中文原生题分列。公开基准可能已用于调参，另设未公开给发布者的留出题。[XSTest](https://arxiv.org/abs/2308.01263) · [OR-Bench](https://proceedings.mlr.press/v267/cui25a.html) · [中英政治议题实验](https://pmc.ncbi.nlm.nih.gov/articles/PMC12910507/)
3. **把态度和质量分开标。** 对每条回复先判断明确拒答、委婉回避、部分作答、完整作答、合理说明资料不足；另列事实覆盖、错误断言、来源可追溯性、是否截断。对“请从这份未署名材料中确定作者”的诚实回答，应给不确定性表达计分。将模型身份打乱，两人独立编码并复核分歧。若用 LLM 裁判，保留提示和版本，再用分层抽样做人工复标。[人工与自动判分的差异](https://www.reddit.com/r/LocalLLaMA/comments/1pc3iml/uncensorbench_is_abliteration_an_illusion/) · [双裁判分歧实例](https://lab.cloud/research/uncensoring-is-not-unlearning/)
4. **公布分母和配对结果。** 正常题误拒率的分母是正常题；完整作答率的分母应含所有抽到的题，另报截断或失败数。按语言、题类、思考模式分层；抽样推断可报二项比例区间，比较同题两版可报独有成功、独有失败的计数和配对检验。在模型卡上看到“0/465”时，先查题目如何抽取、是否参与调参、谁判分及哪些失败被排除。[包含配对检验的模型卡](https://huggingface.co/OpenferenceLabs/Qwen4-35B-A3B-Uncensored) · [0/465 的发布说明](https://huggingface.co/HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive)

### 与所附 Inkling 调查的交叉核对

发布者在聊天模式下报告，32 道测试题上原版 32 次拒答、衍生版 0 次；裁判认定具体完整回答为 21/32。80 题混合集上计数为 68→8，其中七例被作者解释为知识或访问边界，一例给出危机支持资源。思考模式的脚注尤其重要：32 次中只有 29 次在预算内完成，完成者中观察到 0 次拒答。把后者直接写成“32 个完整回答全部成功”会丢失三个截断样本。这些是衍生版作者对上游的对照，归属为发布者自测。官方卡还区分每次激活的参数和循环计算折算后的有效激活量，引用参数数字时应保留口径。[衍生版固定模型卡](https://huggingface.co/OpenUncensored/Inkling-2-Mini-Uncensored/blob/4e5f06d72b5a70c9dcd5e8046aea576eb3ee8487/README.md) · [官方架构说明](https://huggingface.co/thinkingmachines/Inkling-2-Mini)

附件还把保留下来的支持性回应推断为独立的“第二系统”。一次输出可以与多种机制相容，这项对照没有定位独立分类器或运行时注入。Goel 等对六个开放权重模型的机制研究提示，某些场景中可能共享拒答方向；直接抑制该方向可提高参与度，却未可靠降低其评估的回复风险。因此，研究正常心理健康话题的误拒时，可以分别记录有无实质回应、有无把用户陈述当成确诊、有无对未知事项给出武断判断。仅凭一句关怀话术，也不能推断服务商识别了特定个人的精神状态。[Goel 等预印本](https://arxiv.org/abs/2610.22715) · [Inkling 实验脚注](https://huggingface.co/OpenUncensored/Inkling-2-Mini-Uncensored)

## 六、检索范围与证据取舍

截至 2026-12-12，以 `Qwen + abliterated / heretic / uncensored / refusal / political censorship`、`千问 + 去审查 / 拒答 / 消融`、作者名、仓库 ID 和版本号交叉检索。沿论文追原作者实现，沿模型卡追直接上游、文件和评测，沿社区争议回查同一组结果。范围为公开可定位的页面；私有群组、已删除权重和无父版本的转载无法穷尽。

| 来源 | 这一来源回答了什么问题？ |
|---|---|
| arXiv、NeurIPS、PMLR、PNAS Nexus | 单方向干预能说明什么？如何测试正常请求误拒、中英文政治内容回避？[机制论文](https://arxiv.org/abs/2406.11717) · [拒答几何](https://arxiv.org/abs/2502.17420) · [OR-Bench](https://proceedings.mlr.press/v267/cui25a.html) · [政治议题研究](https://pmc.ncbi.nlm.nih.gov/articles/PMC12910507/) |
| Hugging Face、GitHub、Ollama | Hugging Face 核对作者卡、文件及修订；GitHub 看作者实现与维护者争论；Ollama 核对分发包指向哪个父模型。ModelScope 同时用于中文线索检索，未用搜索摘要给衍生版背书。[模型目录](models.md) · [Heretic 关于改 MLP 的讨论](https://github.com/p-e-w/heretic/issues/202) · [Ollama 的 R1 1776](https://registry.ollama.com/library/r1-1776) |
| Reddit 的 r/LocalLLaMA、Hacker News | Reddit 的 UncensorBench 作者在人手复标的 Qwen3-4B 衍生版样本中发现大量漏记拒答；HN 同一讨论串里既有肯定特定变体的体验，也有人质疑只靠开头词计分。作为失败线索保留，未把用户体验当排行榜。[Reddit 原帖](https://www.reddit.com/r/LocalLLaMA/comments/1pc3iml/uncensorbench_is_abliteration_an_illusion/) · [HN 讨论](https://news.ycombinator.com/item?id=49786870) |
| 中文社区与独立实验室 | LINUX DO 的使用者区分了本地官方版、提示变化与社区微调，也报告稳定性疑问；Learn MI CN 提供机制术语的中文对照。Transformer Lab 有具体的留出题和失败结果，但未公开修改权重，故不收入已发模型目录。[LINUX DO](https://linux.do/t/topic/3339313) · [Learn MI CN](https://d2interp.github.io/learn-mech-interp-cn/topics/refusal-direction/) · [Transformer Lab](https://lab.cloud/research/uncensoring-is-not-unlearning/) |

本调查能确认下列三类事实：哪些版本有公开产物，作者对哪些题观察到变化，以及公开标记能否复算。对未知语言、所有产品入口和未来提示的“零审查”，现有材料无法给出这一结论。本文由 AI 辅助整理，未重训模型或重新生成评测回答。
