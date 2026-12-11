# Pol2 Signal Engine 0.3.0 公开状态

## 版本

- 版本：**0.3.0**
- Python 分发名：<code>pol2-ir</code>
- Python 导入包：<code>pol2_ir</code>
- GitHub 仓库目录名：<code>Pol2-Signal-Engine</code>
- Python：3.12

## 公开范围

0.3.0 提供可公开安装和运行的 v6 单次观察链路：

- 原文和语义分段输入。
- 固定观察模版、受控枚举、JSON object 响应和 schema 校验。
- 程序归一、typed <code>FactRef</code>、九类领域视图和成员派生。
- 38 份当前 manifest、36 个 frozen、2 个 hold。
- 38 张决策表、342 行和 38 份规则组文件。
- 原生特征引擎、scope 内冲突裁决、跨 scope 聚合、runtime coverage、<code>FeatureProof</code> 和 <code>FeatureCaseProof</code>。
- 六类公开信号、多段聚合和独立参考策略适配器。
- Web 演示、测试、wheel 审计和候选 manifest 工具。

可用入口：

~~~bash
uv sync --frozen --extra dev
uv run pol2ir info
uv run python deploy/v6_demo_server.py
~~~

<code>pol2ir decide</code> 已在当前公开版本注册，是 0.3.0 的 v6 CLI 入口。真实模型运行仍需要可用 profile 和 API key；<code>pol2ir analyze</code> 属于 legacy 链路。

## 已知边界

- 当前发布和生产决定是 **HOLD**，没有生产认证。
- 当前公开清单是 16 个顶层域、38 份 manifest，其中包括 <code>ATOM-AFFECTIONATE-EXPRESSION</code>。36 个 frozen/可运行，2 个 hold：<code>ATOM-AI-DEPENDENCY-EXPLOITATION</code>、<code>ATOM-STRUCTURAL-OPPRESSION</code>。
- 38 份 manifest、342 行决策表和 38 份规则组文件不等于全部原子已验证，也不等于开放世界全覆盖。
- v6 holdout 已消费，不能复用；v7 holdout 尚未建立。不得上传、发布或重新伪装 holdout 作为新证据。
- v6 主路径使用原生特征引擎，不使用 Prolog 两轮推理。Prolog 和 native/SWI parity 仅供 legacy 兼容路径。
- 外部模型必须兼容 chat/completions、返回 JSON object，并返回一个位于 <code>approved_response_models</code> 白名单中的响应模型。
- 模型只填观察表，不决定真值、特征、coverage、proof、signal 或策略。任何 schema、证据、时间或证明缺口都失败关闭。
- <code>unknown</code> 和 <code>not_covered</code> 必须复核，不能默认放行。
- Web 演示服务和本地策略适配器不是生产服务、法律判断或自动处置系统。
- 生产解除 HOLD 仍需要新的封存证据、目标环境验证、访问控制和运行时审计；候选 manifest 生成成功不等于 GO。
