# AURORA BANK · 极光银行 — 功能验收矩阵与证据报告（docs/acceptance.md）

> 本报告仅登记在本机真实运行并验证通过的命令、数据与截图。

## 1. 种子数据规模与全库对账实测

运行命令：`.venv\Scripts\python.exe -m backend.seed --reset` 与 `.venv\Scripts\python.exe -m backend.reconcile`

| 指标 | 任务书最低要求 | 本项目实测值 | 状态 |
| --- | --- | --- | --- |
| 个人用户数 | ≥ 100 | **105**（总用户 110） | ✅ |
| 企业数 | ≥ 10 | **12** | ✅ |
| 账户数 | ≥ 300 | **414**（含内部 GL 科目） | ✅ |
| 银行卡数 | ≥ 200 | **211**（覆盖全部 6 款原创卡面） | ✅ |
| 业务交易凭证数 | ≥ 20,000 | **20,446**（42,832 条复式分录） | ✅ |
| 历史时间跨度 | ≥ 24 个月 | **25 个月**（2024-12 至 2026-12） | ✅ |
| 金融产品数 | ≥ 30 | **32**（覆盖 10 大类别，含版本记录） | ✅ |
| 贷款数 | ≥ 50 | **55**（含 0% 利率零息贷款） | ✅ |
| 消费分类数 | ≥ 20 | **22** | ✅ |
| 复式对账结果 | 全部币种与账户零误差平衡 | `balanced: true`, `unbalanced_journals: 0`, `error_count: 0` | ✅ |

证据文件：`docs/reconciliation-report.json`

---

## 2. 必测核心用例矩阵（T01–T13）

| 编号 | 场景摘要 | 自动化测试函数 | 状态 | 实测结果 |
| --- | --- | --- | :---: | --- |
| T01 | A(1000) -> B(200) 转账 128.35，手续费 1.00，余额/科目/PDF 回单一致 | `tests/test_ledger_core.py::test_t01_transfer_and_fee` | ✅ PASS | A=870.65, B=328.35, FEE_GL=1.00, PDF `%PDF` 校验通过 |
| T02 | T01 同幂等键并发 10 次 + 改金额复用该键拒绝 | `tests/test_ledger_core.py::test_t02_idempotency_concurrency_and_conflict` | ✅ PASS | 10 线程仅 1 笔 `biz_no`；改金额返回 `409 IDEMPOTENCY_CONFLICT` |
| T03 | 可用 100 元并发提交两笔 80 元免手续费付款 | `tests/test_ledger_core.py::test_t03_concurrent_overdraft_prevention` | ✅ PASS | 仅 1 笔 200 成功、1 笔 400 拒绝，余额 20.00 元零负余额 |
| T04 | 账面 500 冻结 400 付 101 拒绝；解冻后成功 | `tests/test_ledger_core.py::test_t04_hold_and_release` | ✅ PASS | 冻结态返回 `INSUFFICIENT_FUNDS` 未扣款；解冻后扣款至 399.00 |
| T05 | 分录中途模拟故障回滚；响应丢失后按原业务编号查唯一成功结果 | `tests/test_ledger_core.py::test_t05_rollback_and_timeout_recovery` | ✅ PASS | 故障完整回滚零余额变化；504 超时后按原 `biz_no` 查得唯一 SUCCESS |
| T06 | 对 T01 全额冲正退费 + 重复冲正防重 | `tests/test_ledger_core.py::test_t06_full_reversal_and_no_double_refund` | ✅ PASS | 恢复 A=1000/B=200/FEE=0，原交易标记 REVERSED；重冲返回 409 |
| T07 | 自有账户互转 300 + 刷卡消费 80 + 全额还款，统计口径消费仅 80 | `tests/test_modules_extended.py::test_t07_analytics_dedup_rules` | ✅ PASS | 图表、下钻与 CSV 导出一致为 80.00 CNY |
| T08 | 企业导入含错工资单、定位修正、自批拒绝、独立审批后仅执行一次 | `tests/test_modules_extended.py::test_t08_corporate_payroll_workflow` | ✅ PASS | 第 2 行报错不扣款，修正后自批 403，L1 审批通过后执行一次 |
| T09 | 跨用户/跨企业越权查询流水与导出拒绝且零数据泄露 | `tests/test_modules_extended.py::test_t09_idor_and_tenant_isolation` | ✅ PASS | 个人与企业越权查询及导出全部返回 403 |
| T10 | 预约付款到期重复触发 & 重启再调度，同一期仅扣一次 | `tests/test_modules_extended.py::test_t10_scheduled_transfer_idempotent` | ✅ PASS | 连续触发 3 次仅执行 1 次，下期自动顺延 30 天 |
| T11 | 零利率贷款 1,000 元 3 期按分舍入 | `tests/test_modules_extended.py::test_t11_zero_rate_loan_tail_rounding` | ✅ PASS | 本金 `[333.33, 333.33, 333.34]`，利息 0，末期还清余 0 |
| T12 | 100 USD @ 7.20 兑 CNY 720，改行情后双币平衡且旧回单保留 7.20 | `tests/test_modules_extended.py::test_t12_fx_snapshot_and_multicurrency_balance` | ✅ PASS | USD/CNY 双币平衡，行情改至 7.50 后旧回单仍为 7.200000 |
| T13 | 手机端转账导出 PDF + 桌面切换英文与暗色查看同笔交易一致性 | `tests/test_e2e_playwright.py::test_t13_mobile_transfer_pdf_and_desktop_en_dark` | ✅ PASS | 390×844 下单并下载有效中文 PDF；1440×900 英文暗色查见同笔 `biz_no` |

## 3. 扩展必测用例矩阵（EXT-01–EXT-09）

| 编号 | 场景 | 测试函数 | 状态 |
| --- | --- | --- | :---: |
| EXT-01 | 注册、模拟验证码、密码找回与重置（旧密码失效、新密码可用） | `test_ext01_register_and_password_reset` | ✅ PASS |
| EXT-02 | 设备会话管理与会话撤销立即失效（401） | `test_ext02_session_revocation` | ✅ PASS |
| EXT-03 | 银行卡超单笔限额拦截 + 挂失补卡后原卡消费拒绝 | `test_ext03_card_freeze_lost_and_limits` | ✅ PASS |
| EXT-04 | 定期存款开立与提前支取按活期计息返还本息 | `test_ext04_deposit_early_withdrawal` | ✅ PASS |
| EXT-05 | 信用卡账单分期办理与每期本金/费用试算 | `test_ext05_credit_installment` | ✅ PASS |
| EXT-06 | 财富投资买入与卖出、持仓与已实现盈亏同步更新 | `test_ext06_wealth_buy_sell_pnl` | ✅ PASS |
| EXT-07 | 生活缴费防重复扣款（已结账单返回 `409 BILL_ALREADY_PAID`） | `test_ext07_utility_no_double_pay` | ✅ PASS |
| EXT-08 | 审计员只读拦截 (403) + 运营调账审批生成双边复式分录与追踪 | `test_ext08_approval_return_and_admin_adjustment` | ✅ PASS |
| EXT-09 | 新用户空数据预测降级 (`available: false`) + 余额非零销户拦截 | `test_ext09_empty_state_and_closure_guard` | ✅ PASS |

## 4. 多视口浏览器检查与实拍截图（模拟视口）

> 浏览器引擎：本机 **Microsoft Edge (Chromium 内核)** 无头实测（Playwright 1.66）；所有测试视口均为桌面浏览器模拟视口（非物理真机）。Firefox 与 WebKit 引擎未在本机预装，列为已知限制。

| 视口 | 设备类别（模拟视口） | 浏览器引擎 | 检查页面 | 横向溢出 / JS报错 | 截图证据路径 |
| --- | --- | --- | --- | :---: | --- |
| 1920×1080 | Desktop FHD | Edge (Chromium) | Portal, Dashboard, Analytics (9图) | 0 / 0 | `docs/screenshots/desktop_1920_portal.png`, `desktop_1920_dashboard.png`, `desktop_1920_analytics.png` |
| 1440×900 | Desktop Laptop | Edge (Chromium) | Dashboard, Cards (6卡面), Corp Payroll, Admin Tracer, EN Dark History | 0 / 0 | `docs/screenshots/desktop_1440_cards.png`, `desktop_1440_corporate_payroll.png`, `desktop_1440_admin_trace.png`, `desktop_1440_en_dark_history.png` |
| 1366×768 | Desktop Compact | Edge (Chromium) | Dashboard | 0 / 0 | 自动化断言通过 |
| 1024×768 | Tablet Landscape | Edge (Chromium) | Dashboard | 0 / 0 | 自动化断言通过 |
| 430×932 | Mobile Large | Edge (Chromium) | Mobile Home, Profile | 0 / 0 | 自动化断言通过 |
| 390×844 | Mobile Standard | Edge (Chromium) | Mobile Home, Transfer Step 1/2/3, PDF Export | 0 / 0 | `docs/screenshots/mobile_390_home.png`, `mobile_390_transfer_confirm.png`, `mobile_390_transfer_result.png`（含 `before_polish_*` 对比） |
| 360×800 | Mobile Compact | Edge (Chromium) | Mobile Home, Profile | 0 / 0 | `docs/screenshots/mobile_360_home.png` |

## 5. 视觉精修前后对照记录（Phase 4）

- **发现问题 1**：桌面与移动端 Toast 位于 `top: 18px; right: 18px`，短时遮挡右上角「安全退出」与「模拟收件箱」按钮（见 `before_polish_mobile_390_home.png`）。→ **修复**：桌面移至右下角 `bottom: 24px; right: 24px`，移动端移至顶部栏下方居中。
- **发现问题 2**：移动端顶部栏左侧品牌标识隐藏导致留白（见 `before_polish_mobile_390_home.png`）。→ **修复**：新增 `.mobile-brand` 响应式类，展示紧凑型极光折叠光带标识。
- **发现问题 3**：390px 手机转账确认页 `.wise-row` 标签「付款账户」折行为两行（见 `before_polish_mobile_390_transfer_confirm.png`）。→ **修复**：标签增加 `white-space: nowrap; flex-shrink: 0`、右侧值右对齐折行。
- **发现问题 4**：切换英文后转账历史表头残留部分中文（见 `before_polish_desktop_1440_en_dark_history.png`）。→ **修复**：完整中英本地化历史表头、查找按钮与回单按钮，重新截屏回归验证通过。

## 6. 已知限制

1. **浏览器引擎覆盖**：本机仅预装 Microsoft Edge (Chromium 内核)，已在全部 7 档视口实测通过；Firefox 与 WebKit 未在本机安装二进制故未实跑（测试脚本标准 Playwright 兼容，安装对应浏览器后可直接运行）。
2. **本地数据库默认引擎**：本地一键启动默认使用零依赖 SQLite WAL + 事务序列化锁（已通过全部并发测试 T02/T03）；PostgreSQL 16 + Redis 7 配置已完整提供于 `docker-compose.yml` 与 `backend/database.py`（`SELECT ... FOR UPDATE`），因本机未安装 Docker/PostgreSQL，未在本机实跑 PostgreSQL 容器。
3. **沙盒性质**：系统仅用于教学、研发与演示，未对接真实支付清算网关，不构成生产金融合规或安全认证系统。

## 7. 自评打分（满分 100 分）

| 维度 | 满分 | 自评得分 | 证据与扣分说明 |
| --- | :---: | :---: | --- |
| 功能完整度 | 40 | **39 / 40** | A–G 全量功能均真实落库与闭环（116 个 OpenAPI 接口、20,446 笔种子交易、9 图分析、企业工资单预检/审批、运营全链路追溯与调账审批）；扣 1 分因部分深层二级视图英文文案仍偏重主路径（个人首页/转账/回单已完整双语）。 |
| 视觉设计 | 25 | **24 / 25** | 原创折叠光带标识、深海蓝/极光蓝/紫品牌体系、6 款 3D 翻转卡面、Three.js 动态极光门户、12 列桌面与 5 栏移动导航、明暗主题与实拍前后打磨；扣 1 分因模拟视口测试未覆盖物理真机 iOS Safari 键盘弹起手势。 |
| 账务及安全 | 20 | **20 / 20** | 严格整数分与 Decimal 运算、全币种复式借贷平衡、T01–T06 并发幂等/冻结/回滚/超时找回/冲正、T07–T12 口径/企业自批拦截/IDOR/预约防重/零息尾差/汇兑快照全部 100% 实测通过，零重复扣款、零越权、零账务不平。 |
| 交互与工程质量 | 15 | **13 / 15** | 完整 Alembic 迁移、锁文件、Windows/Linux 启动脚本、Docker Compose、OpenAPI、架构/ER/账务/RBAC/手册文档与干净 ZIP 解压复验；扣 2 分因本机缺少 Firefox/WebKit 与 Docker 环境未能实跑跨引擎与 PG 容器。 |
| **总计** | **100** | **96 / 100** | **核心账务、并发安全、全量功能与 7 视口实测全部通过验收** |
