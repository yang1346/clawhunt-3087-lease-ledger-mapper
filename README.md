# 交付项目 — #3087 【S2-IMP-021】会员空间平台 · 租约台账映射器

- 交付族：`mapper_reconcile`（导入映射器 + 查重/对账（列别名 → 目标对象））
- 套件来源：`Reusable_Tools/task_kits/mapper`
- 目标对象：`lease`（`source_type=lease_ledger`）
- 状态：`assembled`（门禁通过，验收 5/5）

## 1. 交付内容

| 目录 / 文件 | 说明 |
| --- | --- |
| `solution/lease_ledger_mapper.py` | **`LeaseLedgerMapper` 本体**：联合清洗、自然键去重、`preview()` 预演 |
| `solution/unitcode.py` + `unit_code_rules.yaml` | 规则驱动的单元编码规范化 |
| `solution/rent.py` | 面积解析 / 单价 → 月租金派生（Decimal） |
| `solution/aliases.yaml` | 列名别名表（`lease_ledger` 组 + 枚举） |
| `solution/errors.py` / `stubs.py` | 问题码收集器 / 企业与合同台账桩件 |
| `solution/fixtures/lease_ledger_3087/` | 40 行虚构样例 + 企业 + 合同 + 手写预期答案 |
| `solution/tests/` | 共享件单测（280 条） |
| `tests/test_criteria_01..05.py` | 五条验收标准的证据（81 条） |
| `deliverable/README.md` | **买家可见说明**：字段对照、租金公式、问题码表、已知差异 |
| `HANDOFF.md` | 交接说明：请复核什么 + 唯一提交命令 |
| `evidence/` | RUNLOG / QUALITY_REPORT / CRITERIA_EVIDENCE / DELIVERY.json |

验收标准（买家逐条核对的就是这些）：

- **#1**（test_assertable）至少 6 种单元编号写法规范化为同一编码（参数化测试）
- **#2**（test_assertable）只有单价时按公式得到的月租金与手算结果一致且 rent_derived=true（测试断言）
- **#3**（test_assertable）承租企业与合同主体不一致时返回 LEASE_CONTRACT_COMPANY_MISMATCH（测试断言）
- **#4**（test_assertable）合同台账未导入时返回 PREREQUISITE_MISSING
- **#5**（test_assertable）40 行虚构样例的预演结果与预期答案文件逐行一致

## 2. 如何运行与测试

在项目根目录 `Projects/3087` 下执行（`$PY` 为 Python 解释器，实测 3.13）：

```bash
PY=E:/ClawHunt_Workspace/Environments/venv-clawhunt/Scripts/python.exe
PYTHONPATH=.
PYTHONIOENCODING=utf-8
$PY -m pytest -q tests
$PY -m pytest -q solution/tests
```

- `tests/` —— 五条验收标准，**81 条通过**
- `solution/tests/` —— 共享件单测，**280 条通过**
- 无需网络、无需数据库、无需 API key；企业与合同台账均为内存桩件。

每条验收标准对应的测试名见 `PLAN.md` 第 5 节；`evidence/CRITERIA_EVIDENCE.md`
给出「验收标准编号 → 测试节点 → 运行记录条目」的可复核对应关系。

## 3. 已知边界（如实）

- **交付范围只含本单（3087）**：共享套件里 3076（会员名册）/ 2957（迁移核对）的夹具与测试
  属于别的工单，未随本交付树提供（原件备份在 `Temp/3087_foreign_fixtures_archive/`）。
- **不声称对接真实系统**：CRM（企业库）、合同台账、数据库均为接口桩 / mock，
  对接点见 `deliverable/README.md` §5。
- **不声称覆盖全部真实写法**：单元编码规则链覆盖工单列举的写法与常见变体，
  真实数据若出现新写法需在 `unit_code_rules.yaml` 加规则（不改 Python）。
- **计价方式缺失时为启发式推断**：预览中标记 `unit_price_basis_inferred=true`，需人工复核。
- **未做数据库写入**：`to_target_rows()` 输出待写入的 `lease` 行，落库需接入写入层。
- **预期答案文件有 5 行与工单正文冲突**：实现按工单执行并显式登记冲突，
  详见 `deliverable/README.md` §6 与 `HANDOFF.md` §2.1。
- 样例数据全部为**虚构数据**；不含客户名称、真实个人信息或企业信息。
- 证据只使用文本 / JSON / 日志，**不使用任何图像类证据**。
- 未跑过的测试不会出现在证据表里；没有真实证据的验收标准一律标记 `MISSING` 并阻塞交付。
- 生产环境性能指标（QPS / 并发 / 端到端时延）不在本单交付范围，未做压测。
