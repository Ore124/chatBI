# 架构与业务口径

## 调用链

```mermaid
flowchart LR
    U[Open WebUI] -->|用户、会话、消息| P[单文件 Pipe]
    P -->|内网 Bearer| A[FastAPI]
    A --> R[结构化规划与授权]
    R --> D[生产 / 质量 / 能源 / MES / 主数据]
    R --> W[申请草稿与确认]
    D --> K[白名单查询编译器]
    K --> G[HTTPX 适配器]
    D --> G
    W -->|仅模拟| G
    G --> M[本地 ASGI 模拟服务]
    G -.显式切换.-> L[内网只读服务]
    D --> F[图表与 Excel]
    A --> S[(SQLite 会话与审计)]
    A -->|SSE| P
    U -->|同源 Cookie| N[Nginx]
    N -->|文件归属检查| F
```

- `backend/app/main.py` 在应用生命周期内创建 WAREHOUSE、模型和门户客户端。模拟模式下，制造接口从 HTTPX 的 ASGI 传输层进入 `mock_server/main.py`，无需单独开放端口。模拟服务校对请求的 KQL，再按结构化计划计算样本结果。它不解析任意 KQL，平台语法兼容性须在内网验证。
- `agent/planner.py` 接受单个受约束的业务计划。规则模式覆盖标准问法。模型模式只发当前问题、北京时间、上一轮结构化选择、指标目录和 Schema，可能含产线、DMC 或筛选值。模型不接收工作簿、结果明细、服务凭据或申请确认权限。模型服务异常时明确报错。
- `agent/runner.py` 负责追问、授权、业务分发和基于执行结果的中文答复。正文由服务器分段发送。当前支持一个主意图，产量与同班 PPM、用电与用气可成组查询。关联使用登记的业务路径。
- `backend/config` 下的 `metrics/catalog.yaml`、`schemas/tables.yaml`、`routes/api.yaml`、`policies/access.yaml` 分别管理指标语义、字段白名单、接口路径和权限限额。部署时只信任经过审核的配置。计算方法由 Python 业务函数实现，YAML 中没有可执行表达式。
- `storage/store.py` 以用户和会话为联合键，在 SQLite WAL 中保留最近的计划、事件引用、工作簿引用、申请和文件归属。单会话通过有时限的数据库条件更新取得独占权，繁忙时返回 `busy`。请求上限 300 秒，异常离线后锁在 360 秒内过期。不同用户可使用相同的 chat_id。
- 审计表 `audit` 记录请求号、用户、会话、动作、来源、指纹、数量、毫秒耗时和状态。请求级指纹来自消息 ID，KQL 调用指纹来自编译结果。查询条件与申请参数可能存在会话状态中，需保护整个数据目录。

## HTTP 契约

| 接口 | 约定 |
| --- | --- |
| `GET /health/live` | 存活检查 |
| `GET /health/ready` | 检查 SQLite 和静态库，返回当前数据和规划模式，不探测内网上游 |
| `POST /api/v1/chat/stream` | 仅供可信门户，`Authorization: Bearer <PIPE_SECRET>` |
| `GET /api/v1/artifacts/{id}?chat_id=...` | 校验门户登录、访问权限和文件归属，未命中返回 404 |

```json
{
  "chat_id": "c-001",
  "message_id": "m-001",
  "user": {"id": "u-001", "role": "user"},
  "messages": [{"role": "user", "content": "Demo-1 昨天 A班产量和 PPM"}]
}
```

Pipe 取 Open WebUI 注入的身份及元数据，过滤文本消息并保留最后 40 条。题目生成等辅助任务不执行查询。服务端仅使用末条用户文本和本会话状态。SSE 各事件的单行 JSON 均带 `request_id`，每 10 秒空闲心跳一次。`status.description` 更新进度，`delta.text` 输出正文，`chart` 和 `artifact` 携带 id、url、title、kind。内嵌图保留独立链接。`error` 返回可公开的 code 和 message，`done.status` 标识完成、部分结果或失败。断流时关闭上游流并取消在途请求。

## 查询规则

可以在对话中输入下列结构化请求。`filters` 的时间边界按北京时间填写，`>=` 包含起点，`<` 排除终点。

```text
组合查询 {"query":{"table":"DemoStops","filters":[{"field":"WorkDate","op":">=","value":"2026-12-12"},{"field":"WorkDate","op":"<","value":"2026-12-13"}],"aggregate":"sum","value":"LostDuration","group":["WorkLine"],"order":"Metric","descending":true}}
```

1. 允许登记表、字段、投影、筛选、分组和排序。筛选操作有 `==`、`=~`、`contains`、`>=`、`<` 和 `in`。聚合有 count、sum、avg、min、max。表、字段和操作符由白名单生成，值按类型编码。只接受结构化输入。管理命令仅由 Schema 服务对登记表生成，MES 优先使用配置，其余按进程缓存。
2. 明细先用同一组条件精确计数，再取预览或全量。预览默认 20 行，上限 100 行，文本最多 20,000 字符。完整结果要求逐表行数一致。分组结果按最终分组数检查。计数和明细为独立请求，若源数据同时变化，校验可能拒绝结果，无法检测行数相同的内容变化。
3. 完整 Excel 只在有效结果上生成，单表最多 1,048,575 行数据，任意表超限或缺行均失败。OpenPyXL 逐行写入，字符串防公式注入，临时文件同目录原子替换。上游 JSON 仍会在内存展开，生产环境应按真实数据量压测并限制导出窗口。
4. 原始数量、时间范围与缺测分开表示。没有记录时返回 `empty`，不完整时返回 `incomplete`，局部缺测时展示有效小计和原因。无有效时间点不生成图表。

## 固定业务口径

| 指标 | 执行规则 |
| --- | --- |
| 实时 OEE / UTREL | ANDON 的 actual ÷ baseline。Utilization 的 productiveDuration 与 plannedDuration 分别转秒后取比率。分母无效时不计算。 |
| 历史 OEE / CT | 按 WorkDate 取 ObservedOee，保留源表比例和目标。CT、UTabs 的未确认字段使用 mock_only 限制。 |
| 小时产量 | 最长七天，先按自然小时和已核实班次切段，班末取结束前一秒。去重端点后有界并发取数，分段差分。换型、回退、缺端点或窗口不连续都标记缺测。只汇总有效时段。 |
| 历史产量 | 生产日、子线和报工号内按版本和时间取最新记录，再按班和日汇总。 |
| PPM | 同产线与班次开始时间匹配唯一报废编码，仅成品和半成品，报废 ÷（良品 + 报废）× 1,000,000。无匹配或多个编码均拒算。 |
| 质量 | 停机沿用源表单位，原因和备注可追问。Reaction Limit 用已选事件组合条件重查措施，多个事件要求选择序号或事件代码。 |
| 能源 | 电能 electric、气能 gas。按表号和小时或日计算（最大值 − 最小值）× ScaleFactor，再汇总。倍率 0 的贡献为 0，无效倍率和不足两次采样的桶标缺测。 |
| MES | 业务输入为北京时间，MeasuredAt 边界减 8 小时查询，结果只转换一次，ReceivedAt 保留原值。DMC 先匹配组件，保留所有唯一 SerialKey，最多 500 个，再逐表校验并纵向合并，保留 SourceTable。DemoReadings 不补造判定或规格限。工序结果单查 DemoRuns。 |
| 作图 | Plotly Basic 由本地静态服务提供。时间序列保留 null 与断线，小时图提供明细。交互输入最多 5 万行，展开点数最多 15 万。GIF 最多 60 帧。Excel 统计排除无效值，散点优先按 SerialKey + RunKey 配对，无共同组合时回退 SerialKey。重复测量须明确选取最新一次。探索性 I-MR 控制限与产品规格限分别计算。 |
| 接口申请 | 仅有数据、字段和条件已核验的 DemoMeasurements 单表明细可生成草稿。摘要展示参数和返回字段。明确确认后，以草稿 ID 唯一约束防止重复提交。查询变化使草稿失效。真实提交在业务层和适配器层均关闭。 |
