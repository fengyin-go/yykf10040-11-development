# 施工作业日志台

施工员、监理和项目经理协同填报每日作业日志、核对工序验收、追踪材料进场与设备调度。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 作业日志 | `daily_log` | 日志 | 施工日期、施工部位、作业内容 |
| 材料进场 | `material_in` | 材料进场 | 材料名称、规格型号、进场数量 |
| 设备调度 | `equipment` | 设备 | 设备名称、设备型号、调度时间 |
| 工序验收 | `inspection` | 工序验收 | 工序名称、验收日期、验收结果 |
| 安全检查 | `safety` | 安全检查 | 检查日期、检查部位、隐患描述 |
| 班组登记 | `worker` | 班组 | 班组名称、值班日期、出勤人数 |
| 砼浇筑记录 | `concrete` | 砼浇筑 | 浇筑部位、浇筑方量、配合比编号 |
| 钢筋验收 | `rebar` | 钢筋验收 | 验收部位、规格等级、绑扎间距 |
| 模板拆除 | `formwork` | 模板拆除 | 拆除部位、浇筑日期、养护天数 |
| 检测报告 | `test_report` | 检测报告 | 报告编号、检测项目、检测结果 |
| 变更签证 | `change_order` | 变更签证 | 变更内容、变更原因、工程量增减 |
| 气象观测 | `weather_log` | 气象观测 | 观测时间、温度读数、风速等级 |
| 余料退场 | `material_out` | 余料退场 | 材料名称、退场数量、退场原因 |
| 节点计划 | `milestone` | 节点计划 | 节点名称、计划日期、实际日期 |
| 现场影像 | `photo_log` | 现场影像 | 拍摄日期、拍摄部位、影像描述 |
| 分包管理 | `subcontractor` | 分包管理 | 分包单位、承包范围、进场日期 |
| 工器具领用 | `tooling` | 工器具 | 工具名称、规格型号、领用数量 |
| 止水节点 | `water_stop` | 止水节点 | 节点部位、止水材料、施工日期 |
| 整改记录 | `rectify` | 整改记录 | 整改事项、责任班组、整改期限 |
| 竣工移交 | `completion` | 竣工移交 | 移交项目、移交日期、接收单位 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 影像归属交接与补证权限办理（I8 / P16 / P17）

现场影像原本只登记存储位置和拍摄部位；本特性为“已选入工序的补证影像”补上
**影像归属交接**与**按补证项的补证权限**，领域逻辑集中在
`backend/app/services/handover_domain.py`，专用路由在 `backend/app/routers/handover.py`，
前端入口为侧边栏「影像归属交接」(`/photo_handover`，`PhotoHandoverView.vue`)。

核心记录（都存在统一 sqlite 的 `hd_*` 集合里，随种子数据初始化 I8 基线）：

| 集合 | 含义 |
| --- | --- |
| `hd_round` | 工序验收单下的补证轮次，如 I8 的本轮 `I8-R1`；旧归档轮 `I8-R0` |
| `hd_item` | 补证项，权限移交的最小单位，如 `BX-I8-01`（P16 所属）、`BX-I8-02`（P17 所属） |
| `hd_grant` | 补证权限授予；同一补证项同一时刻只有一条「有效」 |
| `hd_photo` | 补证影像/拍摄凭记（P16、P17、P18…），`uploader_actor` 登记时快照、永不改写 |
| `hd_handover` | 档案员开具的影像归属移交记录（A→B，按项生效，重复重送幂等） |
| `hd_receipt` | 原件核收/封存记录与收讫联状态；`original_submitter_actor` 只认原提交人 |
| `hd_posting` | 收讫联向工序验收入账的台账，一张原件一条，重复补传不重复记账 |
| `hd_signoff` | 监理从工序验收提交的本轮签认（含当时影像/提交人核对） |
| `hd_archive` | 归档记录与不可变快照，按原归档号（如 `DA-I8-R1-01`、旧档 `DA-I8-R0-01`）只读 |

身份通过请求体 `actor` 或 `X-Actor` 头传递：`archivist`（档案员）、`A`（监理A）、
`B`（监理B）、`intake`（影像收件台）；前端交接台选择的办理人会写入
`localStorage.workbench.actor`，通用模块请求自动带 `X-Actor`。

关键规则（均有端到端断言覆盖）：

- 移交只作用于记录点名的补证项；同一工序的其他补证项（P17 / `BX-I8-02`）不跟着换人。
- 移交生效后新监理可立即在原轮补近景，不必等旧提交人原件齐套；旧监理对自己的旧登记
  只读，无论从 `/api/handover/photos`、`POST /api/photo_log` 还是 `POST /api/inspection`
  提交新照片，或对旧镜像行执行撤回/核销，都返回 `{ok:false,message:"越权…"}`。
- 收件台晚些核收 A 预先登记的 P16 时，按登记时的提交人 A 与文件登记接入待办/封存，
  不算 B 提交，也不恢复 A 的权限；收讫联入账同样只证明原提交人的那张照片。
- 相同移交重送、相同核收/原联重送、重复签认、重复归档均幂等：不会出现两份有效本轮
  权限，也不会把一张照片算两次。
- 归档签认前核对本轮实际用到的影像与提交人（P16=A、P17=A、近景 P18=B）；归档后
  本轮写入被锁，只能按原归档号读取当时快照；I8 旧归档 `DA-I8-R0-01`（P09/P10）独立可读。

主要接口：

```text
GET  /api/handover/actors
GET  /api/handover/board?inspection_no=I8
GET  /api/handover/rounds/I8-R1/todo
GET  /api/handover/items | /photos | /handovers | /receipts | /postings | /archives
GET  /api/handover/archives/{archive_no}
POST /api/handover/photos            # 补证登记（按补证项当前权限鉴权）
POST /api/handover/handovers         # 档案员开具移交
POST /api/handover/receipts/receive  # 影像收件台核收封存
POST /api/handover/receipts/slip     # 补传收讫联并入账（幂等）
POST /api/handover/signoff           # 监理本轮签认
POST /api/handover/archive           # 档案员归档签认
# 通用入口同样接入同一裁决：
POST /api/photo_log                  # values 带 工序编号/补证轮次/补证项编号 即走补证登记
POST /api/inspection                 # 同上；actions 支持「补证签认/提交签认/签认」
POST /api/photo_log/{id}/actions     # action「补传收讫联/补传原联」+ values.slip_no
```

### 一键场景验收

`/workspace/verify/run_scenario.py` 会自启一个使用独立 sqlite 库的后端（自动选端口），
严格按任务顺序执行「登记 P16 → 移交 B → B 补近景 P18 → 核收 P16 → 同一轮待办核对 →
A 两入口提交被拒 + 旧登记只读 → 查 P17 与 I8 旧归档 → B 工序签认 → P17 原联补传两次 →
跨入口补 P16 原联并核对归属 → 归档并按原号只读」，共 65 条断言：

```bash
/workspace/backend/.venv/bin/python /workspace/verify/run_scenario.py
# 对已运行的干净服务执行：SCENARIO_BASE_URL=http://127.0.0.1:8000 \
#   /workspace/backend/.venv/bin/python /workspace/verify/run_scenario.py
```

