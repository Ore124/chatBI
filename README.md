# ChatBI · 制造业数据分析助手

> **公开演示版**　所有制造数据由本地模拟服务生成。产线、数据字典、接口路径和业务编码均为示例。外部适配器展示如何接入自有数据源，需要按实际契约调整。

独立 FastAPI Agent 负责查询、计算、导出、绘图与接口申请。Open WebUI 通过一个 [Thin Pipe](openwebui/chatbi_pipe.py) 提供独立模型入口。首期支持单台服务器、多进程、多用户。默认使用本地制造业模拟数据和中文规则规划器，无需内网或模型密钥。

- [开发交接指南 · 准备 3 个 Tool 和 9 个 Skill，复制新对话开场指令](docs/handoff.md)
- [架构、接口与业务口径](docs/architecture.md)
- [场景示例与验证步骤](docs/examples.md)
- [Windows、Docker、既有门户部署和数据源接入](docs/deployment.md)

## 启动本机演示

在项目根目录打开 PowerShell。需要 Python 3.12 和使用 Linux 容器的 Docker Desktop。首次构建需获取 Python 包和镜像。已准备好环境时可跳过安装。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "./backend[test]"
if (-not (Test-Path .env)) {
    .\.venv\Scripts\python.exe -c "import secrets,pathlib; p=pathlib.Path; p('.env').open('x',encoding='utf-8').write(p('.env.example').read_text(encoding='utf-8').replace('PIPE_SECRET=', 'PIPE_SECRET='+secrets.token_urlsafe(32), 1))"
}
docker compose --profile demo up -d --build
.\.venv\Scripts\python.exe -X utf8 deploy/demo.py
```

进入 [本机 Open WebUI](http://127.0.0.1:8096)，用 `.data/demo-user.json` 的 email 和 password 登录，选择“制造业 ChatBI”。首次安装仅用于专属空白演示门户，会创建独立管理员和普通用户，安装 Pipe 并授予该用户读取模型的权限。安装脚本可重复执行。请保管好 `.env` 和 `.data`，避免将演示账号用于生产。

| 尝试输入 | 应看到的结果 |
| --- | --- |
| Demo-1 昨天 A 班产量和报废 PPM | 良品 9,980 件，报废 20 件，2,000 PPM |
| Demo-2 昨天每小时产量趋势 | 24 个时段，5 个缺测，图下可查看明细 |
| 昨天用电排行 Top 3 | 拖动时间滑块查看各小时排行 |
| Demo-1 昨天停机损失帕累托图 | 降序柱状图及累计占比 |
| DMC-001 昨天导出 Excel | 10 个关联产品，双表合计 50 条 |
| Excel Pressure 和 Force 散点图 | 从本会话刚导出的工作簿配对绘图 |

模拟数据随北京时间滚动生成，另保留 2026-12-12 和 2026-10-09 两个回放日。指定样本外日期会返回空结果。`docker compose --profile demo stop` 停止演示并保留数据。

## 模型与验证

DeepSeek V4.1 Flash 的 API 模型标识配置为 `deepseek-flash`，见 [DeepSeek 模型列表](https://api-docs.deepseek.com/zh-cn/api/list-models/)。模型密钥仅由 Agent 持有。确认可向模型服务传输问题及业务元数据后，在服务器端设置 `DEEPSEEK_API_KEY`。`PLANNER=auto` 在存在密钥时启用模型，`offline` 强制离线，`model` 在缺少密钥时拒绝启动。修改后重建 Agent 容器。切换模型不会开启内网数据源或真实写操作。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q backend/tests
# 本机 Edge 无头浏览器，要求上面的独立门户运行中，使用离线规划和模拟数据
.\.venv\Scripts\python.exe -X utf8 deploy/check_portal.py
```

浏览器验收截图保存在 `output/playwright/verified.png`。项目运行时从本地加载 Plotly.js Basic 3.1.0，许可见 [Plotly MIT](backend/app/static/plotly-LICENSE.txt)。
