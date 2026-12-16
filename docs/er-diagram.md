# AURORA BANK · 数据库 ER 图与关键索引说明

## 1. 核心实体关系图 (ER Diagram)

```mermaid
erDiagram
    USERS ||--o{ USER_SESSIONS : has
    USERS ||--o{ LOGIN_HISTORIES : records
    USERS ||--o{ ACCOUNTS : owns
    USERS ||--o{ CARDS : holds
    USERS ||--o{ ENTERPRISE_MEMBERS : joins
    ENTERPRISES ||--o{ ENTERPRISE_MEMBERS : includes
    ENTERPRISES ||--o{ ACCOUNTS : owns
    ENTERPRISES ||--o{ PAYROLL_BATCHES : initiates

    ACCOUNTS ||--o{ ACCOUNT_MEMBERS : shares
    ACCOUNTS ||--o{ HOLDS : locks
    ACCOUNTS ||--o{ LEDGER_ENTRIES : posts
    ACCOUNTS ||--o{ TRANSFER_ORDERS : debits_or_credits

    LEDGER_JOURNALS ||--|{ LEDGER_ENTRIES : contains
    LEDGER_JOURNALS ||--o| LEDGER_JOURNALS : reverses
    TRANSFER_ORDERS }o--|| LEDGER_JOURNALS : settled_by

    PAYROLL_BATCHES ||--|{ PAYROLL_ITEMS : contains
    APPROVAL_REQUESTS ||--o{ APPROVAL_ACTIONS : logs

    USERS ||--o{ DEPOSIT_CONTRACTS : opens
    USERS ||--o{ LOANS : borrows
    LOANS ||--|{ LOAN_SCHEDULES : schedules
    USERS ||--o{ HOLDINGS : owns
    MARKET_ASSETS ||--o{ HOLDINGS : priced_by
    PRODUCTS ||--|{ PRODUCT_VERSIONS : versions
```

## 2. 关键表与索引设计

| 数据表 | 关键索引 / 唯一约束 | 工程与风控作用 |
| --- | --- | --- |
| `users` | `UNIQUE(username)`, `UNIQUE(email)`, `INDEX(role, status)` | 唯一账号定位与按角色状态检索 |
| `user_sessions` | `UNIQUE(token_hash)`, `INDEX(user_id)` | O(1) 会话令牌哈希校验与实时会话撤销 |
| `accounts` | `UNIQUE(account_no)`, `UNIQUE(system_code)`, `INDEX(owner_user_id, status)`, `INDEX(enterprise_id, status)` | 客户/企业/内部总账科目快速定位及隔离校验 |
| `ledger_journals` | `INDEX(biz_no)`, `INDEX(journal_type)`, `INDEX(posted_at)`, `INDEX(reversal_of_journal_id)` | 按业务编号全链路追溯与冲正单向防重校验 |
| `ledger_entries` | `INDEX(account_id, posted_at)`, `INDEX(journal_id, currency)`, `INDEX(category_code)` | 20,000+ 流水高效分页检索、财务分析聚合及按币种借贷平衡对账 |
| `idempotency_records` | `UNIQUE(initiator_id, operation, idempotency_key)` | 数据库级唯一约束，彻底杜绝并发重放导致的重复扣款（T02） |
| `scheduled_executions` | `UNIQUE(schedule_id, period_index)`, `UNIQUE(biz_no)` | 预约与周期任务按计划与期次去重，服务重启亦不重复扣款（T10） |
| `enterprise_members` | `UNIQUE(enterprise_id, user_id)` | 企业租户隔离与角色权限边界校验（T08/T09） |
| `payroll_batches` | `UNIQUE(batch_no)`, `INDEX(enterprise_id)`, `INDEX(file_hash)` | 工资单批次管理与重复文件哈希检测 |
| `loan_schedules` | `UNIQUE(loan_id, period_no)` | 贷款分期还款计划顺序扣款防重（T11） |
| `audit_logs` | `INDEX(biz_no, created_at)`, `INDEX(action)`, `INDEX(actor_user_id)` | 不可篡改审计追踪 |
