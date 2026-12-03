# 海洋环境监测数据分析系统

海洋学家、监测工程师和数据分析师共同管理海洋监测站点，记录水质与生物多样性数据，分析生态环境变化趋势后按监测周期编制评估报告。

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

## 设备投用 × 数据校准联动（dev_eq17 / CLK8 / CLK9）

校准联动的核心规则集中在 `backend/app/services/linkage.py`，设备与校准服务只做状态流转和分派：

- **作用域隔离**：资格只认「设备编号 == 仪器编号」且同一校准项目；同站备用设备（dev_eq18 / CLK10）的独立已确认校准不能替代 dev_eq17 的依据。
- **写回修复**：旧的 `EquipmentDeployService._on_status_change` 在 `store.edit("equipment_deploy")` 事务里通过 `store.rows("data_calibration")` 拿到的是另一连接反序列化的副本，修改从不落库——表现为设备「标记运行」工作台显示已办、校准列表却卡在待校准。现在 `store.mutate_rows()` 在同一事务内跨模块写回；「标记运行」只追加 `run_events`，**不再改写校准状态**，重复标记也不会抹去检验留痕。
- **签发闸门**：未签发的不合格复测草单（CLK9，已接单）不中止本班仍有效的 CLK8；CLK9 经「标记不合格/签发复测」正式签发后，同仪器同项目禁止再开新采样（设备动作 `新开采样` 与 `POST /api/linkage/sampling-attempt` 都会拦截并写 `sampling_attempt` 留痕）；原投用受理记录（`equipment_commission`，受理号 `SL-DEV_EQ17-CLK8-20261203-01`，回执未到、依据 CLK8、来源齐全）始终可查。
- **接办核验**：数据校准页通过 `GET /api/linkage/verification-worklist` 拿到按投用联动记录组织的复测清单，对 CLK9 执行动作 `接办核验`（带 `values.接办人`/`operator`）后，复检接办人（秦精度）同步写回校准记录与联动台账。
- **统一口径**：设备列表与 `GET /api/equipment_deploy/{id}` 的 `qualification` 投影、`GET /api/linkage/qualification?equipment_id=&item=&acceptance_no=` 全部调用同一个 `CalibrationLinkage.evaluate`，工作台与详情不再对不上。
- 前端在「设备部署」「数据校准」页内嵌 `src/components/LinkagePanel.vue`（资格核验、投用登记、原受理号续采/新一轮、接办清单、联动台账、备用设备状态），每行新增「详情」按钮打开完整投影弹窗。

演练脚本（仅用标准库，默认打 `http://127.0.0.1:8000`）：

```bash
python3 -I backend/scripts/eq17_linkage/drive_scenario.py   # 全新库上按任务书完整跑一遍 48 项断言
python3 -I backend/scripts/eq17_linkage/verify_final.py    # 对当前库做只读终态核对（25 项）
```

当前库已按任务场景办理到终态：dev_eq17 凭 CLK8 发出投用（原受理号回执未到）→ CLK9 接单草单阶段凭原受理号续采放行 → CLK9 正式签发不合格后新一轮采样被拦截 → 秦精度接下 CLK9 复检；同站备用 dev_eq18/CLK10 独立确认且自身有效、不可替代。
