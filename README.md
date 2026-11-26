# 退役电池包收货与安全放行系统

面向拆解中心的收货、隔离、拆解、检测、安全放行、仓库拣货与下游签收一体化应用，并包含 **回收运输交接链（预约→仓内封签→门岗核车→途中改道/事故→回收厂接收/拒收→回仓再验）**。
技术栈：**Vue 3 + Vite（前端）**、**FastAPI + SQLAlchemy（后端）**、**PostgreSQL（数据库）**。

---

## 1. 业务能力与规则落地

| 需求点 | 实现位置/行为 |
| --- | --- |
| 每包唯一序列号；重复扫码只返回原收货单 | `services/receiving.py::receive_pack`，响应字段 `duplicated=true` |
| 收货单显示隔离位、责任班组、未完成前置项 | 收货单与包列表均返回 `pending_preconditions`（碰撞/浸水未复检、热事件未结案、缺隔离位/班组） |
| 整批隔离 vs 单包隔离 | `freeze_batch` / `quarantine_pack`；整批冻结挡住同车所有包，单包隔离仅冻结风险包 |
| 双方见证扫码建立包→模组父子关系 | `services/dismantling.py::link_module`，两名见证者必须不同 |
| 重贴标签保留旧号、操作者、时间，两人分别确认 | `label_history` 表 + `relabel` 两阶段接口（发起→第二人确认生效） |
| 无法确认父子关系的模组隔离待核 | `register_unknown_module`：`pack_id=NULL、unknown_parent=true`，工单挂起，**绝不自动归到最相似序列号** |
| BMS 正常不能抵消碰撞/浸水历史 | `services/safety.py::echelon_blockers` 明确提示该原则，必须有复检合格回执 |
| 校准过期 / 绝缘失败 / 热事件未结案禁止梯次利用 | 同上函数的硬门禁，任一命中即 409 拒绝 |
| 8 种状态互不混淆 | `enums.PackStatus`：接收、隔离、拆解、待检、待审批、可复用、待回收、已出库 |
| 退回补检后旧放行单失效 | `_void_active_approvals`：旧单 `voided`，待拣货单 `corrected`，已通知买家收到更正通知 |
| 仓库只能按已批准去向拣货 | `warehouse.pick` 校验放行单有效性并沿父子链重新校验 |
| 出库单限数量、用途、收货人 | 梯次利用批准时自动生成 `outbound_orders`，超限量出库被拒绝 |
| 买家拒收只能退回隔离待复核 | `sign_off(rejected)`：包回到 `quarantined+frozen`，不自动回可用库存 |
| 装车货物不能删除，只能召回/退运 | `recall_or_return`，历史出库单与审计日志保留 |
| 数量核对：放行/拆出/称重/已发差额未解释阻止结清 | `compute_reconciliation` + `close_batch`（409 `reconciliation_blocked`） |
| 单包策略下每次拆分/换标/出库沿父子链重校验 | `revalidate_parent_chain` 在拣货、装车前强制执行 |
| 全链路留痕 | `audit_logs` 表 + `/api/audit/logs` |
| 回收厂 14:00 停收、当日最多 2 包，预约占容量 | `services/transport.py::book_appointment` / `capacity_snapshot` |
| 两种合规排法：两辆单舱 13:00 发→13:20 到（两车/两次出车/逐包封签）；双隔舱 13:10 发→13:30 到（一车两舱/分舱封签） | `verify_arrangement`，接口 `POST /api/transport/arrangements/verify` |
| 普通厢车不得承运 | 派车即 `409 ordinary_vehicle_forbidden`（`VEH-BOX`） |
| 待复检包不得借同车合格包搭车 | `pack_transport_eligibility` 逐包判定；RCP-3 装入双舱后复核 `approval_list=false`，不生成放行码 |
| 出车前四项复核：批准清单/包装/隔舱/司机危品资质，少一项不生成门岗码 | `evaluate_checklist` + `issue_gate_pass`（`409 departure_checklist_incomplete`） |
| 门岗核车：车牌/封签/厂状态/现场车牌一致才放行，出厂包置“已出库” | `gate_verify_and_exit` |
| 车牌或目的厂状态一变，旧出门许可即失效 | `change_vehicle_plate` / `stop_plant_early` 批量作废旧 `GatePass`，承运端 `original_appointment_valid=false` |
| 道路封闭改道：新路线须在许可区域且赶得上 14:00；超区拒绝该方案，误窗则释放容量+通知仓库改约 | `report_road_closure`（`route_outside_permitted_area` / `rebook_required`） |
| 事故、厂方逐包接收/拒收、拒收只退拒收包、已出库包退回释放预约容量 | `report_accident` / `plant_decision` / `initiate_return` / `receive_return_to_warehouse` |
| 回仓再验：合格解冻恢复待回收；不合格重新隔离并作废旧回收批准 | `reinspect_returned_pack` |
| 换牌/提前停收/改约/容量释放/退回再验全程通知 + 承运端有效性视图 | `carrier_notifications` 表、`GET /api/transport/notifications`、`/carrier-board` |

### 1.1 回收运输交接链样例（种子 R-T 场景）

- 目的厂 `PLANT-GY 绿源合规回收厂`：**14:00 停收、当日容量 2 包、去程 20 分钟**，许可区域 `Z-NORTH / Z-EAST / G107-AUX`。
- 车辆：`VEH-S1`、`VEH-S2` 两辆合规危品**单舱**车；`VEH-D1` 一辆合规**双隔舱、允许混运**车；`VEH-BOX` 一辆**普通厢车（禁运）**。
- 司机：`DRV-HAZ-001 马卫国`（危品资质有效）、`DRV-NOHAZ 钱普通`（无危品资质）、`DRV-EXP 冯过期`（资质过期）。
- 包件 R-T 批次：`RCP-1`、`RCP-2` 检测合格且有有效“回收”批准（`pending_recycle`）；`RCP-3` **绝缘不合格、待复检**，无回收批准。
- 两种合规排法验收数值：单舱两车均 **13:00 发 / 13:20 到**，每车 1 包占 C1，合计 2 辆车、2 次出车；双隔舱 **13:10 发 / 13:30 到**，RCP-1→C1、RCP-2→C2，合计 1 辆车、1 次出车、2/2 舱。两者都在 14:00 前到厂且恰好占满 2 包容量。
- 前端「运输交接」页提供两种排法只读验算、一键搭建两种排法、以及换牌/提前停收/三种改道/事故/拒收/退回再验/重置场景的全部操作。

### 样例 L-7（种子数据自动播种）

- **P-1**：碰撞记录（COL-2026-001）且未复检；**P-2 / P-3 / P-4**：身份链完整、检测合格、无共同热事件。
- 前端「L-7 场景」页或 `POST /api/scenario/l7/compare` 可对比两种策略（仿真在独立事务中回滚，不污染真实数据）：
  - 整批冻结：P-1~P-4 全部不可放行，待拣货单 0、买家通知 0；
  - 单包隔离：P-2/P-3/P-4 先放行（3 张拣货单、3 条买家通知）；P-3 收到迟到浸水回执后仅暂停 P-3，旧放行单失效、拣货单更正、买家收更正通知，P-2/P-4 继续流转；P-1 拆解发现失配重贴标签 → 模组 `M-UNKNOWN-9` 隔离待核、工单挂起。

---

## 2. 测试账号（种子数据，无密码，登录后请求自动带 `X-Username` 头）

| 账号 | 姓名 | 角色 | 班组 |
| --- | --- | --- | --- |
| `u_receiver` | 王接收 | 接收员 receiver | 收货一班 |
| `u_dismantler` | 李拆解 | 拆解员 dismantler | 拆解一班 |
| `u_dismantler2` | 赵拆解 | 拆解员 dismantler（双见证/换标第二人） | 拆解二班 |
| `u_safety` | 陈安全 | 安全工程师 safety | 安全工程组 |
| `u_warehouse` | 孙仓储 | 仓库 warehouse | 仓储班 |
| `u_downstream` | 周买家 | 下游买家 downstream | 华东储能公司 |
| `u_dispatch` | 程调度 | 运输调度 dispatcher | 运输调度组（预约/派车/改道/改约） |
| `u_gate` | 卫门岗 | 门岗 gate | 门岗班（复核/放行码/核车出厂） |
| `u_plant` | 厂收货 | 回收厂 plant | 绿源回收厂（到厂接收/拒收/提前停收） |
| `u_admin` | 管理员 | 中心管理员 admin | 中心管理组（可执行全部环节 + 场景重置） |

种子检测设备：`DEV-OK`（校准有效 1 年）、`DEV-EXPIRED`（校准已过期 30 天，用于验证门禁）。

---

## 3. 一键启动（Docker Compose）

```bash
# 在本仓库根目录（含 docker-compose.yml 的目录）
docker compose up --build
```

- 前端：http://localhost:8080
- 后端 API：http://localhost:8000
- 交互式 API 文档（Swagger UI）：http://localhost:8000/docs
- 首次启动自动建表并播种 L-7 场景数据。

---

## 4. 本地开发启动（容器内预装运行时方式）

### 4.1 后端

```bash
cd backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
# 数据库指向本机 PostgreSQL（预装库 ccdev，或自建 battery_demo）
export DATABASE_URL="postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/battery_demo"
.venv/bin/uvicorn app.main:app --reload --port 8000
```

服务启动时自动 `create_all` 建表并播种；Swagger UI：http://127.0.0.1:8000/docs。

### 4.2 前端

```bash
cd frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com --cache=./.npm-cache
/opt/node-22/bin/npm run dev      # http://127.0.0.1:5173 ，/api 已代理到 8000
# 生产构建/预览
/opt/node-22/bin/npm run build && /opt/node-22/bin/npm run preview   # http://127.0.0.1:8080
```

---

## 5. 验证方式

### 5.1 自动化测试（49 个用例：原 27 + 运输链 22）

```bash
cd backend
# 先建测试库：psql -h 127.0.0.1 -U ccdev -d ccdev -c "CREATE DATABASE battery_test;"
DATABASE_URL="postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/battery_test" \
  .venv/bin/python -m pytest tests/ -v
```

原有 27 例覆盖：重复扫码、收货单前置项、整批/单包隔离、出库包只能召回、角色鉴权、双见证、同人见证拒绝、未知模组隔离与工单挂起、换标两人确认与留痕、碰撞/浸水 BMS 不可抵消、复检解除、校准过期、绝缘失败、热事件结案、退回补检失效与下游更正、拒收回隔离、召回退运、数量核对阻截结清、L-7 双策略对比与回滚无污染。

`tests/test_transport.py` 新增 22 例，覆盖本题交接链：

- 种子主数据与 RCP-1/2 可运、RCP-3 绝缘待复检不可运；
- 两种合规排法的 **13:20 / 13:30 到厂时间、包→隔舱归属、车辆/出车/舱位占用**；
- 预约窗口（晚于 14:00 拒绝）与容量（第 3 包 `capacity_exceeded`）；
- 普通厢车 `ordinary_vehicle_forbidden`；单舱无 C2、双舱一舱一包；
- RCP-3 装入双舱后 `approval_list=false` 且不发码（不得搭车）；
- 缺司机/无危品资质/资质过期/包装不合格均 `departure_checklist_incomplete`；
- 单车全链路出厂→到厂→接收；两辆单舱实际占用两车、容量归零；
- 换牌使旧码 `gate_pass_invalid`、重发后可出厂；回收厂提前停收释放预约、作废门岗码、承运端显示失效；
- 改道合法（13:30+10=13:40 采纳）、超许可区域 `route_outside_permitted_area` 且状态不变、+40 分→14:10 误窗 `rebook_required`/容量恢复 2/通知改约/承运端失效/可改约次日；
- 事故→退回→回仓→再验合格恢复 `pending_recycle`，已出库退回释放预约容量；
- 厂方部分拒收只退 RCP-2、容量按接收数核减、再验合格；再验不合格隔离并作废批准；
- 派车角色鉴权；场景重置（含派车/放行码外键顺序）后恢复干净 R-T 场景。

### 5.2 L-7 命令行演示

```bash
DATABASE_URL="postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/battery_demo" \
  .venv/bin/python demo_l7.py
```

### 5.3 界面手工验证路径

1. 用 `u_receiver` 登录，在「收货/隔离」页扫码收一包并再次扫同一序列号 → 提示返回原收货单；
2. 「L-7 场景」页点击运行仿真，对比两种策略的可放行包、待拣货单、买家通知；
3. 切 `u_safety`：查看 P-1 门禁（碰撞未复检）→ 对 P-2 批准梯次利用（自动生成出库单与买家通知）；
4. 切 `u_warehouse`：拣货 → 装车；切 `u_downstream`：拒收 → 回「收货/隔离」确认包回到隔离冻结；
5. 「仓库/核对」页对 L-7 尝试结清 → 存在差额时被阻止，填写解释后可结清。
6. 用 `u_admin`（或分别用 `u_dispatch/u_gate/u_plant/u_warehouse`）进入「运输交接」页：
   - 顶部直接看到两种合规排法验算：A 两辆单舱 **13:20** 到、占 2 车 2 车次；B 双隔舱 **13:30** 到、占 1 车 2 舱，包→舱归属正确；
   - 点「一键：两辆单舱 + 逐包封签」或「一键：双隔舱 + 分舱封签」→ 在派车单上依次「出车前四项复核」「生成门岗放行码」「门岗核车→放行出厂」；
   - 双舱场景可验证：「生成门岗码」前一切正常；若把 RCP-3 选入预约并装入 C2，复核会出现红色阻塞、无法生成放行码；对 `VEH-BOX` 普通厢车派车会被直接拒绝；
   - 出厂后点「封路改道 +10 分（合法）」显示新 ETA 13:40；点「+40 分赶不上窗口」则预约变 `released`、容量恢复、承运端「原预约已失效」并出现改约通知；「改道：超出许可区域」返回 409 且仍保持在途；
   - 「上报事故 / 发起退回 / 仓库确认回仓 / 回仓再验合格或不合格」走通退回再验；到厂后可逐包选择接收/拒收（拒收必须填原因）；
   - 在车辆表对 `VEH-D1`「临时换牌」→ 旧放行码失效，需重新复核签发；在回收厂卡片点「提前停收」→ 当日预约释放、有效门岗码作废、承运端显示失效；
   - 顶部「重置运输场景」可随时恢复初始 R-T 数据反复演练。

### 5.4 运输交接链接口快速验证

```bash
# 两种排法验收
curl -s -X POST http://127.0.0.1:8000/api/transport/arrangements/verify \
  -H 'Content-Type: application/json' -H 'X-Username: u_admin' \
  -d '{"mode":"dual_split"}' | python -m json.tool
# 承运端有效性 / 通知 / 容量
curl -s -H 'X-Username: u_admin' http://127.0.0.1:8000/api/transport/carrier-board
curl -s -H 'X-Username: u_admin' http://127.0.0.1:8000/api/transport/notifications
```

运输链全部接口挂在 `/api/transport/*`，同样可在 Swagger UI（`/docs`）查看并带 `X-Username` 头调试。

---

## 6. 实际执行过的验证结论（本工作区）

- ✅ `pytest tests/`：**49 passed**（原 27 例无回归 + `test_transport.py` 22 例；PostgreSQL `battery_test` 库，真实 PG 18.1）。
- ✅ `demo_l7.py`：输出与既有结论一致（整批冻结可放行 `[]`、拣货单 0、通知 0；单包隔离初始 `['P-2','P-3','P-4']`、拣货单 3、通知 3；P-3 迟到浸水后 `blocked`、更正通知 1、P-2/P-4 继续；未知模组 `M-UNKNOWN-9` 为 `quarantine_review` 且 `pack_id=None`），种子重构未影响原演示。
- ✅ 真实 HTTP 端到端抽验（uvicorn 实跑于 `:8011` + 本机 PostgreSQL `battery_demo`，httpx 脚本）：
  - 两种排法：`two_single` 两车均 `13:20` 到、`totals={vehicle:2,trip:2}`；`dual_split` `13:30` 到、`{vehicle:1,trip:1}`，`compliant_arrangement=true`；
  - RCP-1/2 `eligible=true`、RCP-3 `eligible=false`（无回收批准 + 绝缘待复检/最近绝缘不合格）；
  - 双舱：四项复核 `all_ok=true` → 发码 → 门岗出厂 `in_transit` → 到厂 → 两包接收 `received`；
  - 换牌：`invalidated_passes=1`、旧码 `409 gate_pass_invalid`、新码出厂 200；
  - 提前停收：释放 1 个预约 + 作废 1 张码、门岗 409、预约 `carrier_show_valid=false`；
  - 改道 +40 分：`decision=rebook_required`、`new_eta=14:10`、`appointment_status=released`、容量 `remaining=2`、承运端原预约失效；超区改道由 pytest 验证为 `409 route_outside_permitted_area` 且状态保持 `in_transit`；
  - 部分拒收：仅退 `['RCP-2']`、再验合格恢复 `pending_recycle`；普通厢车派车 `409 ordinary_vehicle_forbidden`；
  - 全链路产生派车/放行码/交接后调用 `/api/transport/scenario/reset` 返回 200 并恢复干净 R-T（HTTP 抽验曾据此发现并修复一个外键删除顺序缺陷，已补回归测试）。
- ✅ 前端 `npm run build` 构建成功（含 `Transport` chunk，无编译错误）；`vite preview`（8080）`/` 与 `/assets/Transport-*.js` 均 HTTP 200。
- ⚠️ 当前容器未安装 docker CLI，`docker compose up --build` **未在本容器内实际执行**；已核对 `docker-compose.yml`、前后端 Dockerfile 与 `nginx.conf`：后端 `COPY app` 自动包含新模块、前端 `/api/` 反代到 `backend:8000`、无新增第三方依赖，在具备 Docker 的环境中可直接一键启动。

---

## 7. 目录结构

```
94/
├── docker-compose.yml          # 一键启动 db + backend + frontend
├── backend/
│   ├── Dockerfile / entrypoint.sh
│   ├── requirements.txt
│   ├── demo_l7.py              # L-7 命令行演示
│   ├── app/
│   │   ├── main.py             # FastAPI 入口（异常处理/CORS/建表播种）
│   │   ├── models.py           # SQLAlchemy 模型（含运输链 8 张表）
│   │   ├── enums.py            # 8 种包状态 + 运输链状态/角色枚举
│   │   ├── seed.py             # 账号/设备/L-7/R-T 运输场景种子与重置
│   │   ├── services/           # 业务规则（收货、拆解、安全放行、仓库、运输交接、L-7 仿真）
│   │   └── routers/            # API 路由（含 transport）
│   └── tests/                  # pytest 49 例（含 test_transport.py 22 例）
└── frontend/
    ├── Dockerfile / nginx.conf
    └── src/views/              # 收货、拆解、检测台、安全审批、仓库、运输交接、下游、L-7、审计
```
