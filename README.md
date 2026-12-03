# 海洋环境监测数据分析系统

海洋学家、监测工程师和数据分析师共同管理海洋监测站点，记录水质与生物多样性数据，分析生态环境变化趋势后按监测周期编制评估报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台（站点页挂补采面板、水质页挂时间轴）
│   ├── src/views/SupplementOrdersView.vue  采样班补采工作单工作台（/supplement-orders）
│   ├── src/components/SupplementPanel.vue / GapTimelinePanel.vue  缺项派发与采纳时间轴
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装（含 supplement.ts）
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/supplement.py  补采工单接口与顶层别名路由
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/supplement.py + gap_time.py  补采闭环与时段归一
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据（SQLite 持久化）
├── scripts/                  stat_a61 补采场景 API/UI 验收脚本
├── .gitignore
└── docker-compose.yml
```

## 站点补采工作单：水质缺项 → 采样班补采闭环

站点登记页除查询站点外，新增「站点水质缺项 · 补采派发入口」面板（`frontend/src/components/SupplementPanel.vue`）：
按 **站点 + 日期 + 时段（上午/中午/下午/晚间）+ 监测项（水温/盐度/溶解氧/pH/浊度）** 筛选水质空缺，
一键派发**站点补采工作单**；侧栏与路由 `/supplement-orders` 是采样班工作台，可领单、凭单送记录、查看采纳/转向。
水质监测页新增「水质空缺时间轴」面板（`frontend/src/components/GapTimelinePanel.vue`），按采纳值口径展示分时段数据。

业务规则（`backend/app/services/supplement.py` + `gap_time.py`）：

- 缺口身份 = `站点（编号/名称均可匹配）| 日期 | 时段 | 监测项字段`；时段由 `监测时间` 归一（`09:00`/「上午」→上午，`15:00`→下午），**下午 21℃ 不会覆盖上午缺口**。
- 同一缺口重复检索/派发只返回同一张可继续办理的工单（幂等）；工单全生命周期唯一，关闭后再次派发仍返回原单。
- 工单状态：`已派发 → 已领单 → 已关闭`。补采人领单后凭单提交记录，后端写入 `water_quality` 并把该记录标记为工单采纳值、关闭工单。
- 原班迟报等普通水质登记（`POST /api/water_quality`）落库时会从工单校验能否填缺：
  工单办理中则作为候选挂单；工单已采纳别的记录则该笔原样保留，标记「未获采用-转向」并指向被采纳的工单与记录，办理人在水质列表 `补采去向` 标签和工单详情中可见。
- 水质时间轴每个时段**只计被采纳的那一份记录**；未采用记录保留在时段原始记录与排除清单中，两份原记录在工单关闭后均可查看。

接口（统一返回 `{ ok, message, ... }`；工单列表返回 `{ items, total, page, size }`）：

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/supplement/gaps?station=&date=&slot=&item=` | 按缺项条件筛选时段覆盖情况与关联工单 |
| `POST /api/supplement/orders` | 派发工单（同缺口幂等，返回 `duplicated` 与原单） |
| `GET /api/supplement/orders?status=&station=&assignee=` | 工单清单 |
| `GET /api/supplement/orders/{id}` | 工单详情（目标、记录、采纳/转向、事件流） |
| `POST /api/supplement/orders/{id}/claim` | 采样班领单，body `{ "assignee": "补采人" }` |
| `POST /api/supplement/orders/{id}/submit` | 凭单提交补采记录，body `{ "values": {"水温读数": "20"}, "reporter": "补采人" }` |
| `GET /api/supplement/timeline?station=&date=&item=` | 采纳值口径的时段水质时间轴 |
| `GET /api/supplement/meta` | 时段/监测项/状态字典 |
| 顶层别名 | `/api/station-gaps`、`/api/gap-timeline`、`/api/supplement-orders`（GET/POST）、`/api/supplement-orders/{id}` 及 `/claim`、`/submit`；另有 `GET /api/analysis/gap-timeline` |

预置演练数据（`app/seed.py`）：站点 `stat_a61`（编号与名称均为 `stat_a61`，运行中）在
`2026-12-03` 仅有一条下午记录 `#8 水温 21℃（15:00）`，**上午水温空缺**，可直接走查：
查上午缺项 → 重复派发（同一工单）→ 领单 → 补采 `20℃` → 原班同窗迟报 `19℃` →
工单显示两份记录（20 采纳、19 转向 #9）→ 时间轴上午只显示 20、下午 21 不受影响。

验收脚本（仅标准库 / Playwright，可对已启动服务重放）：

```bash
# 后端 API 全链路 38 项断言（默认 http://127.0.0.1:8000，可用 --base-url 指向临时实例）
python3 /workspace/scripts/verify_a61_scenario.py --base-url http://127.0.0.1:8000
# 真实浏览器 UI 走查 34 项断言（需先安装 playwright 与 chromium）
node /workspace/scripts/ui_walkthrough.mjs
```

> 路由顺序说明：`app/routers` 中固定前缀路由（supplement/analysis/stats）先于通用资源路由
> `/api/{module}/{entry_id}` 注册，避免 `/api/analysis/*`、`/api/supplement/*` 被动态路由以 int 校验拦截。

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
| 站点登记 | `station_register` | 监测站点 | 站点编号、站点名称、所属海域 |
| 水质监测 | `water_quality` | 水质数据 | 监测站点、水温读数、盐度读数 |
| 浮游生物调查 | `plankton_survey` | 浮游生物记录 | 调查站点、网具型号、采样深度 |
| 底栖生物调查 | `benthos_survey` | 底栖生物记录 | 调查站点、底质类型、采样工具 |
| 沉积物分析 | `sediment_analysis` | 沉积物样品 | 采样站点、采样深度、粒度组成 |
| 营养盐监测 | `nutrient_monitor` | 营养盐数据 | 监测站点、硝酸盐浓度、磷酸盐浓度 |
| 赤潮预警 | `red_tide_alert` | 赤潮记录 | 发生海域、优势藻种、藻密度 |
| 海气观测 | `meteorological_obs` | 气象数据 | 观测站点、风速读数、风向数据 |
| 海流测量 | `current_measure` | 海流数据 | 测量站点、流速数据、流向数据 |
| 生物多样性评估 | `biodiversity_index` | 评估记录 | 评估区域、Shannon指数、Simpson指数 |
| 污染源排查 | `pollution_source` | 排查记录 | 排查区域、污染类型、疑似来源 |
| 栖息地制图 | `habitat_map` | 栖息地图层 | 图层名称、覆盖海域、底质类型 |
| 设备部署 | `equipment_deploy` | 设备记录 | 设备编号、设备类型、部署站点 |
| 数据校准 | `data_calibration` | 校准记录 | 仪器编号、校准项目、标准值 |
| 调查航次 | `research_voyage` | 航次档案 | 航次编号、调查海域、起止日期 |
| 模型模拟 | `model_simulation` | 模拟记录 | 模拟主题、模型类型、输入参数 |
| 评价报告 | `assessment_report` | 报告档案 | 报告标题、监测周期、评价海域 |
| 协作单位 | `cooperation_unit` | 协作档案 | 单位名称、协作内容、协作周期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
