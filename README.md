# 签名网关

接收签名请求并按证书类型分配签名通道，核验签名结果、记录操作审计和证书轮换。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          SQLite 数据仓库（事务内跨模块快照）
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
| 证书管理 | `certificate` | 证书 | 证书编号、证书类型、颁发机构 |
| 签名通道 | `channel` | 通道 | 通道编号、通道类型、当前负载 |
| 签名请求 | `request` | 签名请求 | 请求编号、请求摘要、请求时间 |
| 签名结果 | `result` | 签名结果 | 结果编号、签名值、签名时间 |
| 轮换策略 | `rotate` | 轮换 | 轮换编号、旧证书号、新证书号 |
| 审计记录 | `audit` | 审计 | 审计编号、操作时间、操作类型 |
| 证书吊销 | `revoke` | 吊销 | 吊销编号、证书编号、吊销原因 |
| 签名策略 | `policy` | 策略 | 策略名称、算法类型、密钥长度 |
| 频率限制 | `throttle` | 频率 | 限制编号、请求上限、时间窗口 |
| 时间戳服务 | `timestamp` | 时间戳 | 时间戳编号、签章时间、时间戳令牌 |
| 批量签名 | `batch_sign` | 批量签名 | 批次编号、待签数量、完成数量 |
| 证书链 | `chain` | 证书链 | 链编号、根证书号、中间证书 |
| 在线验证 | `ocsp` | 在线验证 | 验证编号、证书编号、验证时间 |
| 加密机状态 | `hsm` | 加密机 | 设备编号、运行状态、密钥槽数、检修状态、检修轮次 |
| 检修读数 | `hsm_readings` | 检修读数 | 设备编号、检修轮次、读数、验收状态 |
| 有效解除 | `hsm_releases` | 解除记录 | 解除编号、设备编号、检修轮次、采用验收读数 |
| 通道待审清单 | `channel_handover` | 待审班次 | 班次、通道编号、检修轮次、验收读数 |
| 密钥备份 | `backup` | 密钥备份 | 备份编号、备份日期、备份方式 |
| 租户隔离 | `tenant` | 租户 | 租户编号、租户名称、签章额度 |
| 异常告警 | `alert` | 告警 | 告警编号、告警类型、告警时间 |
| 批量签章 | `batch` | 批量签章 | 批次编号、任务数量、完成条数 |
| 链上存证 | `notarize` | 存证 | 存证编号、交易哈希、存证时间 |
| 额度管理 | `limit` | 额度 | 额度编号、日剩余量、月剩余量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 加密机检修与通道接班

加密机状态新增一条完整检修流转，供签名通道接班使用：

```text
运行中 --停接--> 停接待检修 --登记读数--> 待验收 --验收通过--> 已验收 --恢复--> 已恢复
                                       \--验收退回--> 验收退回 --登记读数--> 待验收
已验收/已恢复 --补报异常读数--> 新一轮停接待检修（旧的有效解除保留）
```

- 动作：`停接`（别名 `转检修`）、`登记读数`（别名 `补报读数`）、`验收通过`（别名 `验收`）、
  `验收退回`、`恢复`（别名 `提交恢复`）。动作参数放在请求体的 `values` 中，
  例如 `{"action": "登记读数", "values": {"读数": "41"}}`。
- `验收` 在对应服务里就是 `验收通过`；`恢复` 就是 `提交恢复`，重复提交只返回既有解除。
- 检修状态只能依照已完成的验收阶段推进：未通过验收时 `恢复` 被拒绝，签名通道接班
  只显示 `待验收 / 待重新核验`，不会新增当班通道。
- 同一轮设备异常只产生一条 `hsm_releases` 解除记录；重复 `恢复` 幂等返回同一条。
- 通道记录用 `关联加密机` 绑定设备（例如 Q1 关联 M1）。接班签认：
  `POST /api/channel/{id}/actions {"action": "接班", "values": {"关联加密机": "M1"}}`，
  也可用专用接口 `POST /api/channel/{id}/handover`。
- 接班成功后生成 `channel_handover` 待审班次，固化采用的检修轮次与验收依据：
  `GET /api/channel_handover/pending?channel=Q1`
- 已办班次详情（重启后仍可查）：
  `GET /api/channel_handover/Q1/detail`，包含原验收读数与验收依据。
