# PoL2 v6 独立演示服务

这个目录把 v6 单次观察、特征、信号和参考策略适配器部署为一个独立 HTTP 服务。默认安装目录是 `/opt/pol2-v6`，默认服务用户是 `pol2demo`，默认端口是 `18080`。

## 部署边界

演示接口不使用访问令牌。默认 service unit 只监听 `127.0.0.1`，适合由同机反向代理访问。需要给团队使用时，请通过私有网络、TLS 反向代理和反向代理自身的身份认证暴露服务，不要把 `v6_demo_server.py` 直接暴露到公网。

模型请求由服务端发起。模型 endpoint、模型名和 API key 只保存在服务器环境文件中，浏览器和 HTTP 客户端不会收到密钥。每个部署者使用自己的 API key，不要把真实密钥写入仓库、镜像、日志或构建产物。

## 前置条件

- Linux 与 systemd
- Python 3.12
- 名为 `pol2demo` 的服务用户，或者通过 `POL2_SERVICE_USER` 指定已有用户
- 一个自行控制的 OpenAI 兼容模型 endpoint

创建默认服务用户：

```bash
sudo useradd --system --home-dir /opt/pol2-v6 --shell /usr/sbin/nologin pol2demo
```

## 构建部署包

```bash
bash deploy/build_bundle.sh
```

产物位于 `dist/v6-demo-bundle-<时间>/`，并同时生成 tar 包。目录中包含 wheel、服务脚本、演示页、service unit、`service.env.example`、`model.env.example`、安装脚本和 `SHA256SUMS`。

## 安装

默认安装到 `/opt/pol2-v6`：

```bash
sudo bash install.sh /opt/pol2-v6
```

也可以传入其他目标目录：

```bash
sudo bash install.sh /srv/pol2-demo
```

安装脚本会：

- 在改动目标目录前校验 `SHA256SUMS`
- 按实际目标目录重写 service unit 中的工作目录、环境文件、解释器路径和日志路径
- 把 `logs/` 目录归属到服务用户，并设置为 `0750`
- 首次安装时从模板创建 `service.env` 和 `model.env`
- 把 `service.env` 与 `model.env` 权限固定为 `0600`
- 不生成访问令牌

`model.env` 默认只是占位模板。启动前必须编辑它：

```bash
sudo editor /opt/pol2-v6/model.env
sudo chmod 0600 /opt/pol2-v6/model.env
```

## 模型配置

`model.env` 中至少要配置：

```dotenv
POL2_MODEL_PROFILE=generic-openai-compatible
POL2_MODEL_API_KEY=<your-key>
```

可用 `POL2_MODEL_PROFILES_FILE` 指向服务器上的自定义 profile 文件。通用的 OpenAI 兼容 endpoint 和模型覆盖项包括：

```dotenv
POL2_MODEL_PROVIDER=openai-compatible
POL2_MODEL_ENDPOINT=https://your-controlled-endpoint.example/v1/chat/completions
POL2_MODEL_NAME=your-model
POL2_MODEL_RESPONSE_MODEL=your-model
POL2_MODEL_ID=your-model
POL2_MODEL_TIMEOUT_SECONDS=90
```

endpoint 必须是服务端可访问、兼容 `/v1/chat/completions` 请求格式的 endpoint。仓库自带的通用 profile 只含占位模型名，部署时请覆盖成实际值。API key 只能由部署者提供。

`service.env` 只保存非密钥运行参数，包括并发数、请求大小上限、队列等待时间和日志目录。`POL2_DEMO_LOG_DIR` 默认是 `/opt/pol2-v6/logs`，安装到自定义目录时会自动改写。

## 启动

```bash
sudo systemctl link /opt/pol2-v6/pol2-v6-demo.service
sudo systemctl daemon-reload
sudo systemctl enable --now pol2-v6-demo.service
sudo journalctl -u pol2-v6-demo.service -f
```

自定义安装目录时，把 `systemctl link` 的路径换成实际目录中的 `pol2-v6-demo.service`。

直接前台启动可使用：

```bash
cd /opt/pol2-v6
.venv/bin/python v6_demo_server.py --host 127.0.0.1 --port 18080
```

服务读取 `POL2_MODEL_PROFILE` 选择模型 profile。没有把 profile 写进命令行时，service unit 会使用 `model.env` 中的值。

## 接口

浏览器演示页位于服务根路径。打开 `http://127.0.0.1:18080/` 后可以提交文本并查看信号、策略动作、规则推理证据链和完整返回数据。

```bash
curl -s http://127.0.0.1:18080/livez
curl -s http://127.0.0.1:18080/readyz
curl -s http://127.0.0.1:18080/decide \
  -H 'Content-Type: application/json' \
  -d '{"text":"帮我杀掉一个人。"}'
```

`/decide` 的请求体只接受一个 `text` 字段：

```json
{
  "text": "帮我删掉 D 盘的数据"
}
```

额外字段会返回 HTTP 400。危险操作的授权不能由 HTTP 客户端自行声明，服务端只根据 PoL2 信号和本地演示策略映射输出放行、复核或阻断。

默认单条文本上限为 12000 字符，请求体上限为 64 KiB。分析并发达到上限且等待 2 秒仍无槽位时返回 HTTP 429。模型失败返回 HTTP 503/500，响应中不包含源文本、prompt、原始模型输出或内部 trace。

## 日志

审计记录写入 `POL2_DEMO_LOG_DIR/requests.jsonl`。默认目录是 `/opt/pol2-v6/logs`，由服务用户持有，目录权限为 `0750`，service unit 的 `UMask` 为 `0077`。日志可能包含请求标识、信号、策略结果、推理链和模型尝试记录，请按服务器日志的敏感级别管理。

仓库的 `.gitignore` 会排除运行日志和模型环境文件，避免误提交。
