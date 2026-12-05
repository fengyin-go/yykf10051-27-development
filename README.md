# 路面检测协作台

检测员协同记录路面裂缝、坑槽和车辙检测数据，分段评定路况等级并核对养护建议。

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
| 路段划分 | `segment` | 路段 | 路段编号、起点桩号、终点桩号 |
| 裂缝记录 | `crack` | 裂缝 | 裂缝编号、裂缝类型、裂缝长度 |
| 坑槽标记 | `pothole` | 坑槽 | 坑槽编号、坑槽面积、坑槽深度 |
| 车辙测量 | `rut` | 车辙 | 车辙编号、车辙深度、车辙宽度 |
| 路况评级 | `grade` | 路况评级 | 评级编号、路段编号、评定等级 |
| 养护方案 | `repair` | 养护方案 | 方案编号、病害类型、处置措施 |
| 纹理检测 | `texture` | 纹理 | 纹理编号、构造深度、摩擦系数 |
| 弯沉检测 | `deflection` | 弯沉 | 弯沉编号、弯沉数值、加载轴重 |
| 芯样采集 | `core` | 芯样 | 芯样编号、采集位置、芯样直径 |
| 标线评估 | `marking` | 标线 | 标线编号、标线类型、逆反射值 |
| 排水设施 | `drainage` | 排水设施 | 设施编号、设施类型、堵塞程度 |
| 材料取样 | `material` | 材料取样 | 取样编号、材料类型、取样日期 |
| 接缝检查 | `joint` | 接缝 | 接缝编号、接缝类型、嵌缝料状态 |
| 日常巡查 | `patrol` | 巡查 | 巡查编号、巡查路线、巡查日期 |
| 抗滑检测 | `skid` | 抗滑检测 | 检测编号、摆式摩擦值、检测速度 |
| 平整度测量 | `roughness` | 平整度 | 测量编号、IRI值、测量长度 |
| 桥面检测 | `bridge` | 桥面 | 桥面编号、桥面铺装、伸缩缝状态 |
| 分幅移交单 | `handover` | 分幅移交单 | 移交单号、幅面、夜间窗口、申请编号、签字人、放行范围 |
| 气候记录 | `climate` | 气候 | 记录日期、气温读数、降水量值 |
| 完工验收 | `accept` | 完工验收 | 验收编号、养护方案、验收日期 |
| 费用台账 | `budget` | 费用台账 | 台账编号、费用类别、发生金额 |

## 桥面分幅放行办理（新增能力）

桥面检测原先只有整桥的通用记录，没有「按幅面分别放行」的办理能力。
新增的分幅放行编排把 **西桥面 / 中间引导区 / 东幅** 拆成独立链路：

```text
检测结论登记（幅面 × 检查范围：通过 / 不通过 / 待复查）
  → 分幅移交申请登记（同一份申请幂等，只生成一笔候选）
  → 局部移交提交（夜间窗口现场引导资源容量 = 1，按候选先后分配）
      ├─ 取得资源：候选 → 待签收
      └─ 未取得资源：转下轮（下一窗口 process-window 再办理）
  → 签字人按分幅移交单核对实际通过范围并签收
      → 待签收 → 已移交（有效移交单），解除该幅实际通过范围的限制、开放入口
      → 自动同步一条「分幅移交交接清单」到完工验收（accept 模块）
```

业务红线（均有自动化测试覆盖，见 `backend/tests/test_bridge_release.py`）：

- 只有复查结论全部「通过」的幅面可进入移交；`东半幅伸缩缝` 登记为不通过后，
  东幅始终 `限行 / 禁止进入`，西幅签字不能跨幅解除东侧限制。
- 同一份西幅移交申请重复登记只返回同一笔候选；同一批次重投不重复分配引导资源；
  同一张移交单重复签收只回查旧签字，不生成第二张有效移交单。
- 一个夜间窗口只有一次现场引导机会：同一局部移交覆盖西桥面与中间引导区时，
  候选更早的西桥面先得有效移交，中间引导区转到 `WIN-20261206-NIGHT`，
  下一窗口办理后才放行。
- 已移交幅面即使换用新申请编号也会被拒绝重发移交单。
- 签字记录（`handover_signature`）与实际放行范围（`release_scope`）单独成集，
  可按幅面或移交单分别回查；完工验收通过 `/api/bridge-release/acceptance`
  查看「哪段先得有效移交、哪处转到下轮、哪幅仍限行」与交接清单。

### 接口（业务判断在 `app/services/bridge_release.py`，路由在 `app/routers/bridge_release.py`）

| 方法与路径 | 作用 |
| --- | --- |
| `GET /api/bridge-release/state` | 办理台聚合数据（幅面/结论/窗口/单据/签字/范围） |
| `GET /api/bridge-release/sections` | 各幅复查状态、通行限制、入口权限 |
| `POST /api/bridge-release/findings` | 登记幅面×检查范围结论 `{section, scope, conclusion}` |
| `POST /api/bridge-release/applications` | 登记分幅移交申请（`application_no` 幂等） |
| `POST /api/bridge-release/partial-handover` | 对可通范围提交一次局部移交并分配窗口引导资源 |
| `POST /api/bridge-release/process-window` | 下一窗口办理转下轮的递延合格区 |
| `POST /api/bridge-release/orders/{id}/sign` | 签字人核对范围后实际签收 |
| `GET /api/bridge-release/orders` / `/{id}` | 移交单查询 |
| `GET /api/bridge-release/signatures` | 旧签字单独回查 |
| `GET /api/bridge-release/release-scopes` | 实际放行范围单独回查 |
| `GET /api/bridge-release/trace?section=西桥面` | 按幅面/单据回查签字与放行范围 |
| `GET /api/bridge-release/acceptance` | 完工验收交接视图与同步清单 |

`/api/handover` 同时作为通用资源模块存在：`GET /api/handover`（统一分页/导出契约）、
`POST /api/handover`（兼容 `{values:{...}}` 登记）、
`POST /api/handover/{id}/actions` 动作 `签收移交`（`remark` 传签字人），
另有 `/api/handover/applications|partial|process-window|orders/{id}/sign|overview|trace` 别名。

前端新增独立办理台页面 **分幅放行**（导航栏 `/release`，
`frontend/src/views/ReleaseView.vue`），可按①登记结论→②申请→③局部移交→
④签收→⑤下一窗口的顺序操作，并展示验收交接与回查面板。

### 验收剧本与测试

```bash
cd backend
.venv/bin/python run_acceptance_scenario.py   # 独立临时库走完整剧本并断言
.venv/bin/python -m pytest tests/ -v          # 含 tests/test_bridge_release.py（服务层 + HTTP）
```

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
