# 执行计划 — #3087 【S2-IMP-021】会员空间平台 · 租约台账映射器：空间单元编码、面积、租金与关联合同清洗

- 生成时间（UTC）：`2026-12-12T23:10:28Z`
- 状态：`planned`
- 平台元信息：类别 `data` · 难度 `hard` · 预算 $155.00（15500 分） · 托管 `funded`
- 原始详情缓存：`Research/raw/details/3087.json`

## 1. 本单摘要

实现 LeaseLedgerMapper（source_type=lease_ledger）。前置条件：已有 committed 的合同台账批次，否则返回 PREREQUISITE_MISSING。列名别名至少包括：单元编号（房号、工位号、位置）、楼层、单元类型（固定工位、独立办公室、流动工位、会议室包月、仓储）、面积（建筑面积、使用面积）、工位数、承租企业、关联合同编号、起租日、到期日、月租金、单价、免租期、押金、租约状态（在租、预定、已退租）、退租日期。目标对象 lease：unit_code、floor、unit_type、area_sqm_x100（以 0.01 平方米为单位的整数）、desk_count、company_id、contract_id、start_on、end_on、monthly_rent_fen、unit_price_fen、unit_price_basis（p

## 2. 交付族与套件

- 交付族：**`mapper_reconcile`** — 导入映射器 + 查重/对账（列别名 → 目标对象）
- 判定置信度：0.77
- 得分：cleaning_rules=7.43，mapper_reconcile=24.35，statemachine_api=1.0，generic_python=1.4
- 套件：`Reusable_Tools/task_kits/mapper`（可用：True）
- 判定信号：
  - [scope] 映射器 ×3 (+5.6)
  - [scope] 列名别名表 ×1 (+2.4)
  - [scope] source_type ×1 (+2.4)
  - [criteria] 样例文件+预期答案文件 ×2 (+2.0)
  - [criteria] 对账/比对一致 ×1 (+1.1)
  - [criteria] 期货数/预演 ×1 (+0.8)
  - [scope] 源列 → 目标字段 ×1 (+1.6)
  - [criteria] 行数虚构样例 ×1 (+0.7)
  - [scope] 台账/名册类表 ×3 (+2.8)
  - + +列别名+来源列 (+2.0)
  - + +source_type+映射 (+1.5)
  - + +样例+预期答案 (+1.5)

## 3. 验收标准清单（买家逐条核对的就是这些）

- [ ] **#1**（test_assertable）至少 6 种单元编号写法规范化为同一编码（参数化测试）
- [ ] **#2**（test_assertable）只有单价时按公式得到的月租金与手算结果一致且 rent_derived=true（测试断言）
- [ ] **#3**（test_assertable）承租企业与合同主体不一致时返回 LEASE_CONTRACT_COMPANY_MISMATCH（测试断言）
- [ ] **#4**（test_assertable）合同台账未导入时返回 PREREQUISITE_MISSING
- [ ] **#5**（test_assertable）40 行虚构样例的预演结果与预期答案文件逐行一致

## 4. 交付文件清单（`Projects/3087/` 内）

- `deliverable/README.md`
- `deliverable/SHA256SUMS`
- `solution/<module>/mapper.py          # 映射器实现（继承 BaseMapper / 对应接口桩）`
- `solution/<module>/column_aliases.yaml # 列名别名表`
- `solution/<module>/synonyms.yaml       # 同义词表样例`
- `solution/fixtures/sample_rows.csv     # 虚构样例数据（≥ 30/40 行，按本单要求）`
- `solution/fixtures/expected_rows.json  # 预期答案文件`
- `tests/test_mapper.py`
- `evidence/RUNLOG.json                 # assemble 阶段真实执行记录（自动生成）`
- `evidence/QUALITY_REPORT.json         # 质量门禁报告（自动生成）`
- `evidence/CRITERIA_EVIDENCE.md        # 验收标准 → 证据表（自动生成）`
- `evidence/DELIVERY.json               # 平台提交载荷（自动生成，不自动提交）`
- `evidence/SUBMIT_COMMAND.txt          # 人工提交命令（自动生成，不自动执行）`

## 5. 测试计划（验收标准 → 测试名）

> 下表是**计划**，不是结果。`status=planned` 表示尚未有真实执行证据；
> `assemble` 阶段只有 RUNLOG 里真实出现并通过的测试节点才能把状态改成 `covered`，
> 否则必须标记 `MISSING` 并阻塞交付。

| # | 类型 | 验收标准 | 计划测试节点 | 状态 |
| ---: | --- | --- | --- | --- |
| 1 | test_assertable | 至少 6 种单元编号写法规范化为同一编码（参数化测试） | `tests/test_criteria_01.py::test_c01_parametrized` | planned |
| 2 | test_assertable | 只有单价时按公式得到的月租金与手算结果一致且 rent_derived=true（测试断言） | `tests/test_criteria_02.py::test_c02_derivation` | planned |
| 3 | test_assertable | 承租企业与合同主体不一致时返回 LEASE_CONTRACT_COMPANY_MISMATCH（测试断言） | `tests/test_criteria_03.py::test_c03_lease_contract_company_mismatch` | planned |
| 4 | test_assertable | 合同台账未导入时返回 PREREQUISITE_MISSING | `tests/test_criteria_04.py::test_c04_prerequisite_missing` | planned |
| 5 | test_assertable | 40 行虚构样例的预演结果与预期答案文件逐行一致 | `tests/test_criteria_05.py::test_c05_golden_file` | planned |

## 6. 时间线（72 小时窗口，内部硬截止 48 小时）

- 平台硬截止（hand-in）：`2026-12-15T23:10:28Z`（剩余 72.0 小时，档位 `ok`）
- 内部硬截止：`2026-12-14T23:10:28Z`（留 24.0 小时做人工复核与提交）
- 截止依据：`assumed award at now + 72h`；窗口估算：True

| 阶段 | 计划时点（UTC） | 距离中标 | 要做什么 |
| ---: | --- | ---: | --- |
| 0 · 计划与脚手架（intake + scaffold） | `2026-12-12T23:10:28Z` | 0h | 生成 PLAN.md、复制套件、建立可运行的空测试骨架 |
| 1 · 核心实现 + 第一条验收标准 | `2026-12-13T07:10:28Z` | 8h | 实现主导功能，先让验收标准 #1 有真实测试通过 |
| 2 · 覆盖全部验收标准 | `2026-12-13T19:10:28Z` | 20h | 逐条补测试；每条的规定阈值（条数 / 性能 / 边界）都要实测 |
| 3 · 冻结功能（feature freeze） | `2026-12-14T07:10:28Z` | 32h | 不再加功能，只修 bug；README 与对照表同步 |
| 4 · 证据固化（assemble） | `2026-12-14T15:10:28Z` | 40h | 跑 assemble：RUNLOG + 质量门禁 + DELIVERY.json，缺证据的条目必须补齐 |
| 5 · **内部硬截止**（internal deadline） | `2026-12-14T23:10:28Z` | 48h | 此时间点之后只允许人工复核与提交，不允许再改代码 |
| 6 · 人工复核 + 提交 | `2026-12-15T07:10:28Z` | 56h | 人工阅读 DELIVERY.json 与 QUALITY_REPORT.md，执行 SUBMIT_COMMAND.txt 中的命令 |
| 7 · 平台硬截止（hand-in window） | `2026-12-15T23:10:28Z` | 72h | 超时 = 本单失败 + 整账号暂停 30 天；必须在此之前提交 |

> **错过窗口的代价**：本单判失败，且该账号被平台暂停 **30 天**。因此 intake 在剩余时间低于
> `18` 小时时**拒绝开工**；内部硬截止之后只允许复核与提交，不再改代码。

## 7. 我们**不会**声称的内容（诚实边界）

- **不声称对接真实客户系统**：所有外部依赖（CRM / 员工目录 / 合同台账 / 数据库）均用接口桩或 mock；README 会写明对接点与替换方式。
- **不使用真实数据**：全部样例为虚构数据；交付物中不出现客户名称，不含任何真实个人信息或企业信息。
- **不声称图像类证据**：本流水线不读取、不生成、不保存任何图片；所有证据均为文本 / JSON / 日志。
- **不声称未跑过的测试通过**：`evidence/RUNLOG.json` 只记录真实执行过的命令与其真实输出；没有证据的验收标准一律标记 `MISSING` 并阻塞交付，绝不编造测试结果。
- **不声称生产级性能**：除非本单明确要求并有实测记录，否则不给出 QPS、并发、端到端时延等生产环境数字。
- **不声称完整实现跨工单依赖**：依赖的其他工单只提供接口桩，联调与真实集成不在本单范围。
- **不自动提交**：`assemble` 只生成 `DELIVERY.json` 与提交命令文本，提交动作必须由人工执行并确认。

## 8. 保密与数据约束（原文）

```text
【数据与保密】只用虚构的测试数据，不得使用任何真实个人信息或企业信息；交付物中不出现客户名称；本单信息仅用于完成本单。
```

---

下一步：`python -m execution_engine.cli scaffold 3087` → 在 `solution/` 写代码、在 `tests/` 写测试 → `assemble`。
