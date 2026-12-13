# ChatBI 开发交接指南

适用于从公开版继续做企业内网适配。**接手后的第一个目标**是用一条已知产线、一个已结束的生产日，依次验证线名映射、历史 OEE 查询、精确计数和会话展示。保留可离线运行的模拟版，其他指标按同样的方法逐项接入。

## 1. 在公司电脑上准备材料

仅在公司允许处理这些资料的开发环境和编程助手中使用原始文件。提供可读的代码和业务规则即可，先移除真实密码、令牌、Cookie、私钥及不必要的生产明细。连接地址和路由可以用占位符替代，联调时在公司环境单独配置。

**首次克隆**可在 PowerShell 运行以下命令。它只移除本次新克隆的公开远程，保留本地代码和历史。已有工作副本请跳过克隆步骤，先核对远程归属和未提交改动。

```powershell
git clone --origin public https://github.com/Ore124/chatBI.git chatBI-internal
if ($LASTEXITCODE -ne 0) { throw "克隆失败，请检查目标目录" }
Set-Location -LiteralPath .\chatBI-internal -ErrorAction Stop
git remote remove public
if ($LASTEXITCODE -ne 0) { throw "请检查公开远程是否已移除" }
git remote
git status --short --branch
```

`git remote` 此时应无输出。需要协作时再关联公司批准的私有仓库。推送到公开仓库的其他分支也会公开相应内容。

如果使用本地文件，可在仓库根目录执行以下命令。`.data/` 已被本仓库的 Git 忽略，放入材料前确认第二条命令能输出匹配的忽略规则。也可以直接在受批准的会话中提供附件。

```powershell
New-Item -ItemType Directory -Force -Path .\.data\handoff\input | Out-Null
git check-ignore -v -- .data/handoff/input/example.py
```

| 材料 | 如何识别 | 需要保留的信息 |
| --- | --- | --- |
| Tool A，查询与文件服务 | 包含查询、认证、主数据、追溯、导出、申请和统计绘图 | 方法签名、请求构造、响应解析、异常分支和参数类型 |
| Tool B，指标换算 | 包含小时产量、历史班产量、班次 PPM | 班次边界、快照字段、去重规则、分母和缺测判定 |
| Tool C，图表 | 包含交互绘图与动画 | 输入列、时间粒度、排行、累计占比和空值处理 |
| 9 个业务 Skill | 可以是单个合并导出文件，也可以分开提供 | 各节标题、业务问法、查询样例、指标定义、澄清条件和例外 |

可选补充一组经脱敏的请求与响应样例及已知答案，保留字段类型、空值和时间偏移。缺少样例时先做静态比对和离线契约测试。原始材料只作参考，避免直接执行旧脚本或将其装入门户。

## 2. 复制到新对话

在公司电脑上用编程助手打开**仓库根目录**，放好文件或附上材料，然后发送下面这段话。若使用其他材料目录，改第一行即可。

```text
请阅读 docs/handoff.md，接手当前 ChatBI 项目。原始 3 个 Tool 和 9 个业务 Skill 见本次附件或 .data/handoff/input/。请结合当前源码做静态比对，不执行旧脚本，不读取或回显密钥。

请先检查 Git 状态、远程归属和当前代码版本，保留已有改动。按交接指南核对全部工具入口和 Skill，列出“原始证据 → 公开版对应位置 → 差异 → 实现与测试”的清单。区分已确认的业务决策、旧版行为和待现场验证的假设。

随后直接继续开发。先在 mock + offline 下验证基线，再实现线名映射和历史 OEE 的首条只读链路，补独立 HTTP 契约和口径测试。按指南继续处理其他已明确的业务模块。遇到缺失的字段、单位或冲突口径，只追问会影响结果的部分，继续其余工作。

保留 FastAPI Agent、Open WebUI Thin Pipe、SSE、模拟数据、多用户隔离和审计。真实参数仅用本地私有配置。不得向公开远程推送内网改动，不将内部材料发给外部模型，不启用真实写操作。在授权范围和连接配置明确后再进行内网只读联调。

完成每个阶段后报告修改文件、测试结果、尚未核实的条件与下一步。将不含密钥的进展记录在 .data/handoff/progress.md，方便下次接续。
```

## 3. 接手时核实基线

公开代码基线为 `cba699f`。如当前版本已有改动，以工作区和测试为准，无需回退。此基线的 49 项模拟与契约测试曾通过。真实上游、实际门户版本和模型账户仍需在目标环境验证。

```powershell
git rev-parse --short HEAD
$env:DATA_MODE = "mock"
$env:PLANNER = "offline"
# 首次使用时创建虚拟环境并安装依赖
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "./backend[test]"
.\.venv\Scripts\python.exe -X utf8 -m pytest -q backend/tests
```

这些测试使用临时数据目录和测试凭据，可以在没有 Docker、模型密钥和真实数据源的情况下运行。需要启动服务时按 [README](../README.md) 初始化 `.env`。安装依赖可使用公司允许的包源。

**要保留的边界**

- [Thin Pipe](../openwebui/chatbi_pipe.py) 只处理门户注入的用户、会话、消息与 SSE。后端 [API](../backend/app/api/routes.py) 保持 `POST /api/v1/chat/stream` 和 `status / delta / chart / artifact / error / done` 契约。业务逻辑不依赖门户内部工具。
- [规划器](../backend/app/agent/planner.py) 输出受约束的 `Plan`，[执行器](../backend/app/agent/runner.py) 负责校验、路由和答复。规则与模型共用执行路径。模型不能直接执行原始 KQL 或代替用户确认申请。
- `DATA_MODE` 控制制造数据源，`PLANNER` 独立控制模型。默认模型标识是 `deepseek-flash`。`auto` 检测到密钥后可发送问题、上轮计划、指标目录和表结构。处理内部元数据时先显式设为 `offline`，后续按批准范围配置模型端点。此设置只控制 ChatBI 运行时，编程助手的资料处理权限需单独确认。
- 当前为单机多进程，SQLite 与文件目录按数据模式分开，资源归属按用户和会话验证。角色权限已接入，工厂和产线级授权、容量与保留策略仍待落实。新门户入口应与其他应用共存。

## 4. 对照原始材料恢复业务

先按功能匹配方法，再核实名称和版本。原版清点为 15 + 3 + 2 个公开入口。版本有变化时记录新增、合并或缺失项。对每个入口标明原文件、函数或章节、输入输出、调用关系、当前模块、差异和测试。真实映射只保存在内部工作区。

| Skill 主题 | 公开版定位 | 联调重点 |
| --- | --- | --- |
| 1. 生产 KPI 与停机损失 | [生产计算](../backend/app/domain/production/service.py)、[小时差分](../backend/app/domain/production/hourly.py)、[停机](../backend/app/domain/quality/service.py) | 实时与历史 OEE 区分，班次窗口、报工版本、报废关联、利用率、CT 和停机单位 |
| 2. 产线设备主数据 | [主数据](../backend/app/domain/master_data/service.py)、[HTTP 适配器](../backend/app/adapters/client.py) | 线名和线号双向筛选、分页、前导零、同名歧义、设备归属和多主机顺序 |
| 3. MES 测试与追溯 | [MES](../backend/app/domain/mes/service.py)、[查询服务](../backend/app/query/service.py) | 工序整体结果单查，组件关联全部产品，再查两张明细表，核实时间过滤实际作用的表 |
| 4. 质量事件与措施 | [质量服务](../backend/app/domain/quality/service.py) | 事件组合键、阈值、围堵、责任人及状态编码，多事件先澄清再重查 |
| 5. 能源与表计 | [能源服务](../backend/app/domain/energy/service.py)、[查询编译](../backend/app/query/compiler.py) | 核实电气通道、倍率、单位与映射，按表计计算差值乘倍率后汇总 |
| 6. 接口申请 | [申请服务](../backend/app/domain/interface_application/service.py) | 有数据的受支持单表、参数类型、归属、草稿失效、明确确认和防重。保留模拟提交 |
| 7. 预览与 Excel 导出 | [查询服务](../backend/app/query/service.py)、[Excel](../backend/app/artifacts/excel.py) | 同条件独立计数、返回列白名单、截断、逐表行数、空结果和公式防护 |
| 8. Excel 测试项分析 | [工作簿统计](../backend/app/visualization/statistics.py) | 复用本会话工作簿，核实配对键、重测歧义、无效值、规格限和控制限 |
| 9. 交互图表与动画 | [图表生成](../backend/app/visualization/charts.py)、[页面模板](../backend/app/templates/chart.html) | 时间桶、缺测断线与原因、小时附表、排行、帕累托、GIF 及静态库复用 |

**三处容易遗漏的适配点**

1. [配置加载](../backend/app/core/config.py) 在导入时读取 [指标目录](../backend/config/metrics/catalog.yaml)、[表字段](../backend/config/schemas/tables.yaml) 和 [接口路径](../backend/config/routes/api.yaml)。`ROUTES_FILE` 只切换网关路由，无法替换这些配置。可参照 [模拟路由](../backend/config/routes/mock.yaml) 创建 `backend/config/routes/site.local.yaml`。私有字段映射若另存 YAML，须显式实现加载及校验。
2. `Demo*`、`WorkLine`、`MeasuredAt` 等逻辑名还出现在编译器的固定查询、领域服务、意图校验、申请草稿、导出和绘图中。优先在真实查询编译和响应转换处映射物理名，保留模拟逻辑名。统一处理筛选、投影别名、关联、排序、分组、计数和 Schema。不可把用户输入拼成物理表名或全局替换所有示例字符串。
3. [模拟接口](../mock_server/main.py) 与客户端共享编译器，并按 `mock_plan` 生成结果。模拟通过只能证明两端遵循同一计划。真实模式不发送 `mock_plan`。在 [HTTP 契约测试](../backend/tests/contract/test_gateways.py) 中用独立预期请求和脱敏响应验证真实分支，覆盖登录、401、超时、空包和截断。

## 5. 按顺序推进和验收

### 第一步 · 跑通只读查询

1. 在参考材料中找到登录、主数据筛选、查询和计数的调用点。核实请求方法、参数位置、认证头、分页和成功码。特别检查旧实现有无漏传线名过滤条件。
2. 先问“Demo-1 线号”，再问“线号 9001 2026-12-12 历史 OEE”。第二问通过 [执行器](../backend/app/agent/runner.py) 的线号分支触发 `resolve → master → Gateway.catalog`。直接传线名查 OEE 会跳过反向映射。沿 `timeseries → details → Gateway.execute → compile_query` 核对生产日、实际值、目标值和源表比例范围。
3. 先用合成数据验证请求和响应，再用获准的只读样本比对线号、日期、计数、实际值与目标值。记录差异及证据，区分“离线通过”和“内网实测通过”。`/health/ready` 只检查本地依赖，无法证明上游可用。

### 第二步 · 扩展指标并防止口径回退

| 复验场景 | 必须保留的结果 |
| --- | --- |
| 实时实际 800，目标 1,000 | OEE 为 80%，分母无效时拒算。相对利用率先统一时长单位 |
| 同报工旧版 100，新版 120 | 日和班统一按报工号取最新版本，版本内取最新时间，只计 120。即使旧日统计直接求和，也保留这项已确认调整 |
| 同班良品 9,980、报废 20 | 仅计同产线同班成品和半成品报废，得到 2,000 PPM。缺记录或编码不唯一时拒算 |
| 小时跨班、换型或累计值回退 | 最长七天，先切小时再切班末，班末取结束前一秒，端点去重。300 回退到 20 时留白并注明原因 |
| MES 时间和追溯 | 北京时间按左闭右开转 UTC。UTC 16:00 显示次日 00:00，导出和绘图不再加八小时。最多 500 个关联产品，双表 30 + 20 行合并为 50 行并保留来源 |
| 计数 1,000、明细 999 | 返回 `incomplete`，不生成 Excel。空结果不扩大时间窗口。预览默认 20 行，最多 100 行 |
| 电气读数、节拍和绝对利用率 | 有效零倍率贡献为零，缺测不补零。核实 CT 位置键、实时字段和 UTabs 线号键后，再逐项检查指标与表配置中的 `mock_only` 限制 |

### 第三步 · 内网与门户联调

在获准的测试环境配置只读账户。当前 `live` 校验需要 `ROUTES_FILE`、`WAREHOUSE_USER`、`WAREHOUSE_PASSWORD`、`CATALOG_ACCOUNT`、`PORTAL_URL`，另需独立的 `PIPE_SECRET`。设置同源 `PUBLIC_URL`，按需提供 `CA_FILE`。核对 [部署手册](deployment.md) 中容器挂载和门户身份校验，重启后确认生效。真实模式失败时应明确报错，保留独立的模拟回归环境。

用两个账号验证文件与会话隔离、角色拒绝、同会话并发、停止生成、图表重开及其他模型共存。生产试点前明确用户可查的工厂和产线范围。`deploy/demo.py` 仅用于专属本机演示门户。真实接口申请继续在业务服务和网关两端关闭。

## 6. 给下一次对话留下进度

将下表复制到本地 `.data/handoff/progress.md`。每完成一条链路更新一行，记录当前分支、提交号、验证命令和未提交改动。只记录证据位置及脱敏结论。再次开新对话时可补充一句“请先读本地进度文件，从下一项未完成的验证继续”。

| 能力 | 参考证据与差异 | 改动和测试 | 当前状态 | 下一步或待确认问题 |
| --- | --- | --- | --- | --- |
| 线名映射 → 历史 OEE | 待填写 Tool 方法与 Skill 章节 | 待填写文件及测试名 | 待比对 | 核实线名过滤和历史比例 |

更多回放问法见 [场景示例](examples.md)，接口与审计约定见 [架构说明](architecture.md)。
