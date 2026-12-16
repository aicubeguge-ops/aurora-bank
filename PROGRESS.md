# AURORA BANK · 极光银行 — 开发进度追踪（PROGRESS.md）

> 所有模块、接口、数据表、测试编号、实测结果与证据路径均已实测更新。

## 技术栈与环境说明

- **本地运行环境实测**：Windows，预装 Python 3.14.11（内置 SQLite 3.50.4）与 Microsoft Edge；本机未预装 Node.js、PostgreSQL、Docker。
- **等价技术栈**：FastAPI 0.168 + SQLAlchemy 2.1 + Alembic 1.20 + Pydantic 2.14 + fpdf2 2.9 + 模块化 ES2022 Web SPA（Aurora CSS + 本地 vendored ECharts 5.5.1 & Three.js 0.160.0）+ Pytest 9.2 + Playwright 1.66，同时交付 `docker-compose.yml`（PostgreSQL 16 + Redis 7 + Aurora App）。

## 阶段进度总览

| 阶段 | 目标 | 状态 | 实测备注 |
| --- | --- | --- | --- |
| Phase 1 | 工程骨架、数据库迁移、大规模确定性种子数据（20,446 笔跨 25 个月）与核心设计系统 | ✅ 完成 | 1.46s 完成播种，414 账户/42,832 分录零误差平衡 |
| Phase 2 | 复式记账核心、鉴权与会话、账户、转账、双边流水、回单、对账与 T01–T06 验证 | ✅ 完成 | T01–T06 真实库并发与回滚测试 100% 通过 |
| Phase 3 | 全量业务模块 A–G 与 T07–T12 + EXT-01–EXT-09 扩展测试 | ✅ 完成 | 21/21 后端与并发测试全部通过 |
| Phase 4 | 视觉精修、中英文/明暗主题、7 档视口 Playwright 验证（T13）与修改前后对比截图 | ✅ 完成 | 2/2 Playwright E2E 通过，0 JS 报错，0 横向溢出 |
| Phase 5 | 完整文档、OpenAPI 导出、启动脚本、ZIP 打包与干净空库解压复验 | ✅ 完成 | 见 `docs/acceptance.md` 干净环境复验记录 |

## 模块完成清单

| 模块 | 范围 | 页面/视图 | 核心 API 前缀 | 核心数据表 | 关联测试 | 状态 | 证据路径 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | 门户与用户中心 | `portal.js`, `profile.js` | `/api/v1/portal`, `/api/v1/auth` | `users`, `user_sessions`, `login_histories`, `portal_contents`, `support_tickets`, `products`, `product_versions`, `mock_inbox` | T09, EXT-01, EXT-02, EXT-09 | ✅ | `docs/screenshots/desktop_1920_portal.png` |
| B | 个人账户与卡片 | `dashboard.js`, `accounts.js`, `cards.js` | `/api/v1/dashboard`, `/api/v1/accounts`, `/api/v1/cards` | `accounts`, `account_members`, `cards`, `holds`, `ledger_journals`, `ledger_entries` | T01, T04, T09, EXT-03 | ✅ | `docs/screenshots/desktop_1920_dashboard.png`, `docs/screenshots/desktop_1440_cards.png` |
| C | 转账与生活缴费 | `transfer.js`, `utilities.js` | `/api/v1/transfers`, `/api/v1/payees`, `/api/v1/utilities`, `/api/v1/receipts` | `transfer_orders`, `payees`, `scheduled_transfers`, `scheduled_executions`, `fx_quotes`, `utility_bills`, `idempotency_records` | T01–T06, T10, T12, T13, EXT-07 | ✅ | `docs/screenshots/mobile_390_transfer_confirm.png`, `docs/screenshots/desktop_1440_en_dark_history.png` |
| D | 信用卡、存贷款与财富 | `finance.js` | `/api/v1/credit`, `/api/v1/deposits`, `/api/v1/loans`, `/api/v1/wealth` | `credit_statements`, `installment_plans`, `deposit_contracts`, `loans`, `loan_schedules`, `market_assets`, `holdings`, `wealth_orders` | T07, T11, T12, EXT-04, EXT-05, EXT-06 | ✅ | `tests/test_modules_extended.py` |
| E | 财务分析 | `analytics.js` (9 ECharts) | `/api/v1/analytics` | `categories`, `budgets`, `savings_goals` | T07, EXT-09 | ✅ | `docs/screenshots/desktop_1920_analytics.png` |
| F | 企业网银 | `corporate.js` | `/api/v1/corp` | `enterprises`, `enterprise_members`, `payroll_batches`, `payroll_items`, `approval_requests`, `approval_actions` | T08, T09 | ✅ | `docs/screenshots/desktop_1440_corporate_payroll.png` |
| G | 运营后台 | `admin.js` | `/api/v1/admin` | `audit_logs`, `system_params`, `notifications` | T06, T08, T09, EXT-08 | ✅ | `docs/screenshots/desktop_1440_admin_trace.png`, `docs/reconciliation-report.json` |
