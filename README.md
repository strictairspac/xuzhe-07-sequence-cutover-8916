# 云岭植物标本馆·采集条码切换

基础设施 / 数据库 · 自增号段迁移与离线租约避让 · 小型纯后端服务

云岭植物标本馆有 11 名馆藏人员，野外小组会提前领走一批可离线使用的采集袋条码。标本入馆后，登记员扫描袋标并关联压制和入柜工序。老登记库停写前，馆员交付现存条码清单，带队员交付仍有效的手持机号段。换库时人工分别检查最大旧号、号段重叠和连续余量，其中任一项遗漏都可能导致两个标本领到同号，或使中央登记卡在临时号段中间。系统输出切换起号和试领凭据，供登记负责人核准后交给新库值班员。

## 模块

1. 旧库条码清册
2. 离线租约检查
3. 连续起号规划
4. MySQL 试领回执

## 核心机制

Python 排序扫描仍有效的闭区间，发现租约交叠即暂缓切换；已入库最大值之后计算可容纳整批试领的最小连续空档。MySQL 临时表以建议 AUTO_INCREMENT 起号载入旧清单，再逐条实领并与规划对照。

一张申请对应一个条码前缀和同一停写快照。仍有效的租约全段保留，已结清租约仅由旧库清单保留已入库号。切换窗口内业务侧需保持静态租约清单，并在写入上限处停止中央配发。演练在会话私有临时表进行。

试领可断点续领。首次执行把试领计划（前缀、起号、数量、写入上限）固定在原任务上，随后每领到一个号就立即写入该任务的回执表，因此重复执行只补领缺的号码，不重复记入已确认回执，也不改动已确认的号码。中断后重新领取会用新的数据库会话重建临时表，从计划中第一个未领号码继续；实领号码与计划不符即判该任务失败，并把实际领到的号码留在任务上。每次执行持有一枚 claim 令牌，接管后旧执行迟到的回执与完成写入都会因 claim 不符被拒绝，不会写进原任务。值班员通过 `GET /api/runs/{id}` 查看 `status`、`error`、`confirmed_receipts` 和 `confirmed_through`；对尚未终结的任务调用 `POST /api/runs/{id}/retry` 可把它重新排队续领。

## 启动

```bash
cp .env.example .env
docker compose up --build -d --wait
docker compose exec -T backend python -m scripts.seed_demo
```

API 网关 `http://127.0.0.1:18476`。直接后端端口为 `19476`，数据库端口为 `17976`。
查看 `/health`、`/api/profile` 和 `/openapi.json`。各端口默认仅监听本地回环地址。

| 服务 | 职责 |
|---|---|
| gateway | NGINX API 反向代理 |
| backend | Python 3.11、FastAPI、Pydantic、SQLAlchemy |
| worker | SQL 持久队列、业务执行和运行证据 |
| db | MySQL 8.0 / 输入、任务、证据和审计 |
| redis | Worker 心跳与依赖健康 |

## 演示权限

三个账户共用本地演示密码 `Xuzhe-lab-2026`。关闭 `SEED_DEMO` 后启动时跳过演示种子。
如需接入其他客户端，使用实际配置覆盖示例签名密钥及数据库口令。

| 账户 | 能力 |
|---|---|
| `viewer@demo.local` | 读取输入、任务和下载已完成证据 |
| `operator@demo.local` | 读取并提交输入和执行任务 |
| `admin@demo.local` | 以上权限及读取审计记录 |

## 业务交班剧本

1. 访问 `http://127.0.0.1:18476/health`，确认数据库与 worker 就绪。
2. POST `/api/auth/login` 取得操作员 JWT。随后的鉴权请求使用 `Authorization: Bearer <access_token>`。
3. GET `/api/batches` 获取交班样本 ID，再 GET `/api/batches/{id}` 读取输入和校验和。
4. POST `/api/batches` 保存这次交班快照，请求示例如下。
5. POST `/api/runs` 携带 `{"input_id":"<新批次 ID>"}` 创建后台执行。
6. GET `/api/runs/{id}` 直到状态为 `succeeded`，检查证据。
7. GET `/api/runs/{id}/export` 下载 JSON。管理员可以从 `/api/audit` 查到创建、排队和完成记录。

```json
{
  "label": "交班验证",
  "data": {
    "prefix": "YLPS",
    "issued": [
      81204,
      81223,
      81226,
      81227,
      81231
    ],
    "leases": [
      {
        "handheld": "YL-FOREST-02",
        "first": 81238,
        "last": 81244,
        "state": "active"
      },
      {
        "handheld": "YL-RIDGE-07",
        "first": 81234,
        "last": 81237,
        "state": "active"
      },
      {
        "handheld": "YL-VALLEY-03",
        "first": 81251,
        "last": 81257,
        "state": "closed"
      }
    ],
    "requested_start": 81232,
    "last_allowed": 81300,
    "receipt_count": 5
  }
}
```

## 目录与配置

- `backend/src/domain/` 包含业务规格、输入、样本和机制实现。
- `backend/src/routes/`、`services/`、`repositories/` 对应接口、执行和存取。
- `backend/src/models.py` 定义用户、批次、任务、运行证据与审计表。
- `backend/src/constants.py` 和 OpenAPI 定义角色与运行状态。任务状态依次为 queued、running、succeeded 或 failed。
- `backend/src/domain/trial.py` 定义固定在原任务上的试领计划；`run_plans` 与 `run_receipts` 表分别保存计划与逐条实领回执。
- `.env.example` 包含回环端口、数据库驱动、Redis 地址、JWT 与 seed 配置。
- 开发时可以用 `docker compose up -d --build backend worker` 单独迭代 Python 服务。BI 或其他下游可读取导出的 JSON。
- 停止并清除本次演示数据使用 `docker compose down -v --remove-orphans`。

## 许可证

本批项目使用 MIT License，见 LICENSE。
