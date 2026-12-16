# AURORA BANK · 极光银行 — 全栈模拟网上银行沙盒

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/aicubeguge-ops/aurora-bank)

> **重要声明**：**模拟环境 · 无真实资金效力**。本系统为网上银行全栈工程沙盒，所有资金、账户、卡片、汇率、行情、贷款、清算及审批流程均为本地模拟数据，不接入任何真实银行、支付网络或证券市场，亦不收集真实身份证件或外部银行凭据，不可描述为已通过生产金融合规或安全认证的系统。

## ☁️ GitHub Codespaces 云端一键运行（零本地环境）

点击上方 **Open in GitHub Codespaces** 徽章（或在仓库页点击 **Code → Codespaces → Create codespace on main**）：
1. 容器将自动安装 Python 依赖与中文字体、执行 Alembic 迁移与 20,446 笔确定性数据播种；
2. 自动在 `8000` 端口启动完整前后端服务并弹出公开 HTTPS 预览页（GitHub 免费账号每月包含 60 小时云端运行额度）。

---

## 一、核心亮点与产品覆盖

- **银行门户与产品中心（A）**：Three.js 极光折叠光带动态背景（低性能/减少动态效果设备自动降级）、3D 翻转卡面、32 款 10 大类产品与利率版本记录、精确存贷款试算器、实时模拟牌价、公告/资讯/帮助与客服工单。
- **个人账户与 6 款原创卡面（B）**：12 列桌面首页 + 移动端 5 栏底部导航（2 次点击从首页常用收款人进入转账表单）；支持活期、储蓄、定期、多币种及联名账户权限；提供极光蓝、曜石黑、香槟金、星空紫、冰川银、翡翠绿 6 款原创卡面，支持翻面、换肤、脱敏、锁卡、挂失补卡及真实限额刷卡规则。
- **转账、多币种换汇与生活缴费（C）**：Wise 风格透明费用与到账核对页，支持本人互转、行内、模拟跨行（正常/延迟/退票/失败）、外币锁价换汇、预约与周期转账（按期次防重）、7 大类生活缴费（防重复扣款）及中英文 PDF 电子回单与对账单导出。
- **信用卡、存贷款与模拟财富（D）**：信用卡额度/账单/还款/分期/积分兑换；定期与大额存单（ACT/365 计息与提前支取）；消费/房/车贷（含 0% 利率末期尾差精确处理）；基金/股票/债券/黄金/外汇可复现模拟行情、自选、持仓成本与已实现/未实现收益。
- **九维智能财务分析（E）**：内置 9 类交互式 ECharts 图表（收支折线、分类环形、月消费柱图、年度资产面积、配置树图、消费热力图、资金流向桑基图、预算进度预警、净资产曲线），支持下钻、无障碍数据表、全局金额脱敏、严格统计口径（排除自有互转与信用卡还款重复统计）及现金流预测。
- **企业网银与工资代发（F）**：独立企业工作区、CSV 模板导入、逐行预检错误行号定位与在线修正、重复文件检测、经办审批分离（禁止自批）、多级审批（超 5 万元触发 L1+L2）、失败行单独重试不重付成功行。
- **运营与风控后台（G）**：运营管理员与只读审计员双角色，按业务编号全链路追溯（申请→审批→凭证分录→冲正→审计日志）、原因必填冻结、严禁直接改写余额（调账走审批生成新分录）、实时全库复式对账、产品版本与汇率管理、CMS 与客服工单回复。

---

## 二、环境依赖与一键启动

### 运行依赖

- **本地零依赖运行**：Python 3.11+（本机已实测 Python 3.14.11，内置 SQLite 3.50+，前端已本地 vendored `echarts.min.js` 与 `three.min.js`，启动后**无需外网或 Node.js**）。
- **容器/PostgreSQL 部署**：Docker & Docker Compose（见 `docker-compose.yml`，集成 PostgreSQL 16 + Redis 7 + Aurora App）。

### 启动命令

**Windows（推荐双击或命令行运行）**：
```bat
start.bat
```
或 PowerShell：
```powershell
.\start.ps1
```

**macOS / Linux**：
```bash
chmod +x start.sh
./start.sh
```

**Docker Compose（PostgreSQL + Redis）**：
```bash
docker compose up --build
```

> 首次启动自动创建虚拟环境、安装依赖、执行 Alembic 迁移并播种 20,000+ 笔跨 25 个月的模拟账务数据；**再次启动自动保留已有数据**。

---

## 三、服务地址与体验入口

| 服务 | 地址 |
| --- | --- |
| 极光银行 Web 门户 & 网银主入口 | `http://127.0.0.1:8000` |
| OpenAPI 3.1 交互式接口文档 (Swagger) | `http://127.0.0.1:8000/docs` |
| OpenAPI JSON Schema | `http://127.0.0.1:8000/openapi.json` |
| 健康检查 Healthcheck | `http://127.0.0.1:8000/api/health` |

### 本地沙盒演示账号（默认密码均为 `Aurora@2026`）

> 可在页面右上角点击「登录 / 切换角色」一键切换，公开预览模式 (`AURORA_ENV=preview`) 自动禁用共享凭据与全局重置。

| 角色 | 用户名 | 邮箱 | 典型体验场景 |
| --- | --- | --- | --- |
| 个人付款人 | `alice` | `alice@aurora.bank` | 多币种账户、6款卡面、2步常用收款人转账、9图财务分析、定存/0息贷/投资 |
| 个人收款人 | `bob` | `bob@aurora.bank` | 核验收到款项、家庭联名账户成员、越权隔离验证 |
| 企业经办人 | `corp_maker` | `maker@xinghe.corp` | 星河智算工资单 CSV 导入、错误行定位修正、提交审批 |
| 企业一级审批 | `corp_l1` | `l1@xinghe.corp` | 逐笔复核工资批次、通过/退回修改 |
| 企业二级审批 | `corp_l2` | `l2@xinghe.corp` | 复核 ≥5 万元大额对公付款与司库报表导出 |
| 运营管理员 | `admin` | `admin@aurora.bank` | 2FA（见模拟收件箱或开发码 `888888`）、全链路追溯、全额冲正、调账审批 |
| 只读审计员 | `auditor` | `auditor@aurora.bank` | 全库复式对账、不可篡改审计日志查阅（所有写操作返回 403） |

---

## 四、常用运维、对账与测试命令

```powershell
# 1. 手动执行全库复式记账对账（支持 --currency / --account-id / --biz-no）
.venv\Scripts\python.exe -m backend.reconcile

# 2. 重置本地沙盒数据库为确定性初始状态（seed=20261216, base_date=2026-12-16）
.venv\Scripts\python.exe -m backend.seed --reset

# 3. 运行全量自动化测试（T01–T12 + EXT-01–EXT-09 + T13 & 7视口 Playwright）
.venv\Scripts\python.exe -m pytest -v

# 4. 仅运行账务并发与扩展接口测试（21 项真实库用例）
.venv\Scripts\python.exe -m pytest tests\test_ledger_core.py tests\test_modules_extended.py -v
```

---

## 五、故障排查

1. **端口 8000 被占用**：设置环境变量 `AURORA_PORT=8080` 后重新运行启动脚本，或关闭占用 8000 端口的进程。
2. **PDF 回单中文乱码**：Windows 默认读取系统 `C:\Windows\Fonts\simhei.ttf`（或 `Deng.ttf`/`msyh.ttc`），Linux 容器镜像已内置 `fonts-noto-cjk`。
3. **2FA 验证码获取**：点击顶部黑色沙盒状态栏右侧「模拟收件箱」即可实时查看所有模拟短信与邮件验证码。
4. **Playwright 浏览器检查**：默认自动调用本机 Microsoft Edge；如在无 Edge 的 Linux 环境运行，请先执行 `playwright install chromium`。

---

## 六、配套文档索引

- [系统架构说明](docs/architecture.md)
- [数据库 ER 图与索引说明](docs/er-diagram.md)
- [复式记账与账务规则](docs/ledger-rules.md)
- [角色与权限矩阵 (RBAC)](docs/rbac-matrix.md)
- [用户使用手册（个人与企业）](docs/user-manual.md)
- [运营管理员手册](docs/admin-manual.md)
- [OpenAPI 3.1 规范文件](docs/openapi.json)
- [功能验收矩阵与实测证据](docs/acceptance.md)
- [开发进度追踪](PROGRESS.md)
