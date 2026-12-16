# AURORA BANK · 复式记账与账务核心规则

## 1. 金额精度与数据类型
- 全系统所有金额字段均采用 **64 位整数（`BigInteger`）存储最小货币单位（分 / Cent）**，严禁使用二进制浮点数（`float`）参与任何余额、手续费、利息或汇率运算。
- 汇率、利率与分期试算全部采用 Python `decimal.Decimal` 高精度十进制运算，并按 `ROUND_HALF_UP` 舍入至分；贷款末期自动吸收舍入尾差，确保 `SUM(每期本金) == 贷款本金` 且末期还清后余额严格为 `0`（见 T11）。

## 2. 科目体系（Chart of Accounts）与借贷平衡
系统为每种支持币种（`CNY/USD/EUR/HKD/GBP/JPY`）自动维护独立内部总账科目（`is_system = true`）：

| 系统科目代码 | 余额方向 (`normal_side`) | 用途 |
| --- | --- | --- |
| `SYS_INITIAL_EQUITY` | `DEBIT` | 沙盒账户期初初始资金对冲科目 |
| `SYS_FEE_INCOME` | `CREDIT` | 转账、外汇、财富交易手续费收入科目 |
| `SYS_INTEREST_INCOME` | `CREDIT` | 贷款利息收入科目 |
| `SYS_INTEREST_EXPENSE` | `DEBIT` | 定期存款/提前支取利息支出科目 |
| `SYS_FX_CLEARING` | `DEBIT` | 跨币种换汇清算科目（源币种与目标币种独立平衡） |
| `SYS_INTERBANK_CLEARING` | `CREDIT` | 模拟跨行清算过渡科目 |
| `SYS_CARD_SETTLEMENT` | `CREDIT` | 银行卡消费商户清算科目 |
| `SYS_UTILITY_CLEARING` | `CREDIT` | 生活缴费清算科目 |
| `SYS_LOAN_PRINCIPAL` | `DEBIT` | 贷款本金应收科目 |
| `SYS_WEALTH_CLEARING` | `CREDIT` | 模拟财富申购赎回托管清算科目 |
| `SYS_ADJUSTMENT_CLEARING` | `DEBIT` | 经审批的运营账务调账过渡科目 |

**核心不变量（对账强制验证）**：
1. 任意已过账凭证 `LedgerJournal`，按其涉及的每一种币种独立满足：`SUM(DEBIT) == SUM(CREDIT)`。
2. 全库任意币种满足：`SUM(全库 DEBIT 分录) == SUM(全库 CREDIT 分录)`。
3. 任意账户 `Account` 满足：`recomputed_balance_from_entries == account.ledger_balance_minor`。
4. 任意账户满足：`SUM(ACTIVE holds) == account.held_amount_minor`。
5. 任意非系统存款类账户严禁出现负可用余额：`available = ledger_balance_minor - held_amount_minor >= 0`。

## 3. 并发控制、幂等与不可变冲正
- **事务并发锁**：PostgreSQL 模式使用按 `account_id` 升序排列的 `SELECT ... FOR UPDATE` 避免死锁；SQLite 模式使用进程锁 + `BEGIN IMMEDIATE` 写入事务序列化，确保并发双扣（T03）仅一笔成功、零负余额。
- **幂等控制**：基于 `(initiator_id, operation, idempotency_key)` 唯一键与规范化请求体 SHA-256 指纹，同键同参返回原结果，同键异参返回 `409 IDEMPOTENCY_CONFLICT`（T02）。
- **不可变冲正**：已过账凭证严禁 `UPDATE` 或 `DELETE`。冲正操作生成一张全新的 `REVERSAL` 凭证，按原凭证借贷反向镜像写入并双向关联，重复冲正返回 `409 ALREADY_REVERSED`（T06）。
- **运营调账**：运营后台禁止直接改写 `Account.ledger_balance_minor`，任何调账均须创建 `LEDGER_ADJUSTMENT` 审批单，批准后生成正规复式分录并记录审批人、原因、原交易编号与审计日志。

## 4. 财务分析统一统计口径
图表、下钻明细和 CSV 导出共用同一服务端规则引擎（`_compute_unified_analytics_rows`）：
- 标记 `is_internal_transfer = true` 的本人账户互转、定存转存、申购赎回划转**排除**在收支统计之外；
- 标记 `is_cc_repayment = true` 的信用卡还款**排除**在消费支出之外，仅在刷卡消费发生时计入一次（T07）；
- 标记 `is_refund = true` 的退款与冲正抵减对应消费，不虚增收入。
