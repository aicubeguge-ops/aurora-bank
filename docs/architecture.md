# AURORA BANK · 系统架构设计文档

## 1. 技术选型与等价替换说明

任务书推荐 TypeScript 全栈（Next.js + NestJS + PostgreSQL + Prisma）。结合本交付环境实测（Windows 预装 Python 3.14.11 + SQLite 3.50.4 + Microsoft Edge，未预装 Node.js / PostgreSQL / Docker），本项目采用 **FastAPI + SQLAlchemy 2.0 + Alembic + Pydantic v2 + 模块化 ES2022 Web SPA（Aurora Design System CSS + 本地 vendored ECharts 5 & Three.js）**，完整保留并验证所有等价工程能力：

| 能力维度 | 推荐技术 | 本项目等价实现 | 等价保障说明 |
| --- | --- | --- | --- |
| API 与契约 | NestJS + OpenAPI | FastAPI + Pydantic v2 + OpenAPI 3.1 | 自动生成 `/openapi.json`、`/docs` 及静态导出 `docs/openapi.json` |
| ORM 与迁移 | Prisma + PostgreSQL | SQLAlchemy 2.0 + Alembic（SQLite WAL / PostgreSQL 双引擎） | 生产/Docker 用 PostgreSQL `SELECT ... FOR UPDATE`；本地零依赖用 SQLite WAL + `BEGIN IMMEDIATE` 序列化锁 |
| 前端与可视化 | Next.js + Tailwind + ECharts + Three.js | ES2022 SPA + Aurora CSS 变量主题系统 + 本地 ECharts 5 + Three.js | 100% 离线运行、零 CDN 依赖，含 12 列桌面栅格、移动 5 栏导航、明暗主题、中英文、9 图表与 3D 动效 |
| PDF 与测试 | Vitest + Playwright | fpdf2（嵌入系统黑体）+ Pytest + HTTPX + Playwright | 支持真实中文 PDF 回单/对账单、多线程并发账务测试与 7 视口真实浏览器检查 |

## 2. 总体架构图

```mermaid
flowchart TB
    subgraph Client["前端层（桌面 12 列 & 移动 5 栏 SPA · 离线可用）"]
        UI["Aurora UI Views (A–G 11大视图)"]
        VIZ["ECharts 5 (9维财务图表) + Three.js (3D光带)"]
        I18N["i18n (zh-CN / en-US) + Theme (Light/Dark/System) + 脱敏"]
    end

    subgraph API["FastAPI 应用服务层"]
        MW["安全中间件 (Bearer/Cookie Session, 限速, 沙盒标头)"]
        R_AUTH["Auth / Portal / User Center (A)"]
        R_PERS["Accounts / Cards / Transfers / Utilities / Finance / Analytics (B–E)"]
        R_CORP["Corporate Payroll & Multi-Level Approvals (F)"]
        R_ADMIN["Admin Ops / Tracer / Adjustment / CMS / Clock (G)"]
    end

    subgraph Core["核心账务与文档引擎"]
        LEDGER["Double-Entry Ledger Engine<br/>整数分 · 借贷平衡 · 有序锁 · 幂等 · 不可变冲正"]
        RECON["Reconciliation Engine<br/>按币种/账户/业务编号试算平衡"]
        PDF["fpdf2 中英文 PDF 回单与对账单引擎"]
    end

    subgraph Storage["持久化层"]
        DB["SQLite WAL (本地默认) / PostgreSQL 16 (Docker)"]
        REDIS["Redis 7 (可选分布式队列/缓存)"]
    end

    UI --> MW
    VIZ --> UI
    I18N --> UI
    MW --> R_AUTH & R_PERS & R_CORP & R_ADMIN
    R_PERS & R_CORP & R_ADMIN --> LEDGER
    R_PERS --> PDF
    R_ADMIN --> RECON
    LEDGER & RECON & R_AUTH --> DB
    API -.-> REDIS
```

## 3. 核心资金流转时序

```mermaid
sequenceDiagram
    participant U as 用户端 (桌面/手机)
    participant API as Transfers API
    participant DB as SQLite WAL / PostgreSQL
    participant LED as 复式记账核心

    U->>API: POST /transfers/quote (获取透明费用与锁价快照)
    API-->>U: 返回总额、手续费、汇兑快照、预计到账时间
    U->>API: POST /transfers (携带 Idempotency-Key + 绑定验证码)
    API->>DB: 开启原子事务 + 有序账户行锁 (BEGIN IMMEDIATE / FOR UPDATE)
    API->>DB: 检查 IdempotencyRecord (同键同参重放 / 同键异参 409 拒绝)
    API->>LED: post_journal (校验可用余额、冻结额、币种借贷平衡)
    LED->>DB: 写入不可变 LedgerJournal & LedgerEntry + 更新余额快照
    API->>DB: 写入 TransferOrder + AuditLog + IdempotencyRecord -> COMMIT
    API-->>U: 返回唯一 biz_no 与电子回单（支持下载 PDF）
```
