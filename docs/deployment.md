# 部署手册

## Windows 本地 API

先执行 [快速开始](../README.md) 中创建 Python 虚拟环境、安装依赖和初始化 `.env` 的命令。项目从源码根目录运行。仅测试 API 时无需启动 Docker 。

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
```

另一个终端可运行下面的示例。`PORTAL_URL` 留空仅限本机模拟调试，文件下载需要相同的 Bearer 和 `X-ChatBI-User`，此时直接使用 `/api/v1/artifacts/{id}?chat_id=local`。浏览器内嵌请使用完整的演示环境。

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/ready
$key = ((Get-Content .env | Select-String '^PIPE_SECRET=').Line -split '=', 2)[1]
$body = @{
    user = @{id='developer';role='user'}
    chat_id = 'local'
    message_id = [guid]::NewGuid().ToString()
    messages = @(@{role='user'; content='Demo-1 昨天 A班 PPM'})
} | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/chat/stream -Headers @{Authorization="Bearer $key"} -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

## 单机 Docker 演示

命令见 [README](../README.md)。demo profile 固定使用 Open WebUI v0.14.0，Nginx 仅发布 `127.0.0.1:8096`。Agent 和门户使用不同命名卷。模拟模式中，模型配置独立于数据配置。完全离线时提前准备镜像和依赖，设置 `PLANNER=offline`。用 `docker compose --profile demo ps` 查看状态。更新后端后使用 `docker compose --profile demo up -d --build agent gateway`，必要时重启 gateway 使 Nginx 重新解析容器地址。更新 Pipe 后重新运行 `deploy/demo.py`。

## 服务器与现有 Open WebUI 共存

以下示例假设门户、反向代理和 Agent 位于同一台服务器的 Docker 网络。保留现有门户入口、模型、登录和 iframe 配置。只在外部网关发布门户 HTTPS。Agent 信任持有服务凭据的 Pipe 提交的用户身份，不应将其聊天接口直接发布到公网。

1. 在服务器上准备单独的部署目录和 `.env`。从示例生成高强度 `PIPE_SECRET`，为每个环境单独生成。设置 `PORTAL_URL` 为 Agent 可以访问的受信任 Open WebUI 根地址，例如 `http://webui:8080`。`PUBLIC_URL` 填用户浏览器看到的同源地址，例如 `https://portal.example.org/chatbi`。后端会将门户 token 发往 PORTAL_URL 做登录验证，请核对主机和传输边界。
2. 将现有门户与 Nginx 加入一个仅对受信任服务开放的网络，在 `CHATBI_NETWORK` 填入网络名。默认 `chatbi-internal`。确保现有门户可以通过所选名称访问，模型调用所需出站连接受控。用下列命令启动 Agent。此模式不启用 demo profile，也不运行任何演示账号脚本。

```sh
docker compose -f compose.yaml -f deploy/server.yaml config --quiet
docker compose -f compose.yaml -f deploy/server.yaml up -d --build agent
docker compose -f compose.yaml -f deploy/server.yaml ps
```

3. 给现有门户进程配置 `CHATBI_BACKEND=http://manufacturing-chatbi-api:8000` 和 `CHATBI_SECRET`，后者等于服务器的 PIPE_SECRET。将 [chatbi_pipe.py](../openwebui/chatbi_pipe.py) 作为独立 Pipe Function 导入，示例 ID 为 `chatbi`，启用并在模型访问控制中授予试点用户或组读取权限。无需为其他应用修改系统提示、全局工具、默认模型或图表权限。若已有同名 ID，请选择新 ID。身份注入参考 [Open WebUI Pipe](https://docs.openwebui.com/reference/plugins/pipe/) 和 [事件机制](https://docs.openwebui.com/reference/plugins/events/)。
4. 将以下 location 加到现有门户所在的 HTTPS server，保留原门户的其他规则。浏览器访问文件时须携带该门户的 token Cookie。代理转发 Cookie，Agent 调用 `/api/v1/auths/` 获取当前用户并校验会话。保持门户原有 WebSocket 支持，避免缓冲流式响应，读取超时应长于 Agent 请求时限。先运行 `nginx -t` 再重载。

```nginx
location ^~ /chatbi/static/ {
    proxy_pass http://manufacturing-chatbi-api:8000/static/;
    expires 30d;
}
location ^~ /chatbi/artifacts/ {
    proxy_pass http://manufacturing-chatbi-api:8000/api/v1/artifacts/;
    proxy_set_header Cookie $http_cookie;
    proxy_cache off;
}
location /chatbi/ { return 404; }
```

5. 用两个试点账号完成 [验收](examples.md)。分别检查模型可见性、历史消息重开、图表资源、拒绝跨账号访问、取消请求和其他应用可用性。老版本门户如不支持 embeds，先使用消息中的同源独立链接。
6. `WORKERS=2` 为默认值，所有 worker 共享主机本地的数据卷 `/var/lib/chatbi`。mock 和 live 各用独立子目录。数据权限见 [access.yaml](../backend/config/policies/access.yaml)。admin、user 可查询、导出和模拟申请，viewer 仅可查询。当前未实现按工厂或产线的行级权限，接入生产数据前需按组织授权范围补齐。每个进程分别限制 ANDON 并发和串行绘图。上线前压测并发、导出内存和磁盘，建立监控、审计保留、备份和文件过期清理策略。现版未自动清理历史文件。多主机部署需迁移会话锁、SQLite 和本地文件存储。

## 模型配置与数据边界

`MODEL_BASE` 为 OpenAI 兼容根地址，默认 `https://api.deepseek.com`。`MODEL_ID=deepseek-flash`，由服务端调用 `/chat/completions` 并请求 JSON。模型密钥仅注入 Agent，不填写在 Pipe、YAML、浏览器或代码里。`PLANNER=auto` 且未设置密钥时自动离线。对模型的 HTTP 契约使用本地替身测试，接入账户后需另验授权、额度、网络和输出。问题、前一轮选择、表结构和指标目录可能含内部业务信息，数据出境或出网须按企业规则审批。仅允许内网推理时设置兼容的受控端点，或强制离线。

## 接入自己的数据源

本仓库提供模拟服务和演示 HTTP 契约。使用自己的查询服务时，按实际情况调整 adapters、字段白名单、指标配置、身份凭据、时区和业务规则。仅将已审核的只读接口接入隔离的验证环境。

私有路由以 backend/config/routes/mock.yaml 为样例，保存为 backend/config/routes/site.local.yaml。服务器叠加配置将路由目录只读挂载到 /etc/chatbi/routes，可将 ROUTES_FILE 设为容器内绝对路径。通过服务器环境注入 WAREHOUSE_USER、WAREHOUSE_PASSWORD 和 CATALOG_ACCOUNT，可用 CA_FILE 指定数据网关证书链。

保持 DATA_MODE=mock 直到在隔离环境内完成适配。切换到 live 前检查网络、权限、计数一致性和导出限制。真实接口申请始终关闭。请勿在仓库中提交私有路由、密钥、用户数据或生成文件。
