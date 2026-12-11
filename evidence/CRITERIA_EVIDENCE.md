# 验收标准 → 证据表 — #3087

- 任务：【S2-IMP-021】会员空间平台 · 租约台账映射器：空间单元编码、面积、租金与关联合同清洗
- 交付族：`mapper_reconcile`
- 测试命令：`python -m pytest -v --tb=short`
- 运行记录：`evidence/RUNLOG.json`（验证 = True）
- 覆盖：5/5；缺失：无

| # | 类型 | 验收标准 | 证据指针（可复核） | 通过的测试节点 | 状态 |
| ---: | --- | --- | --- | --- | --- |
| 1 | test_assertable | 至少 6 种单元编号写法规范化为同一编码（参数化测试） | `$ runlog:assemble-tests#1` | `tests/test_criteria_01.py::test_c01_at_least_six_spellings` | ✅ covered |
| 2 | test_assertable | 只有单价时按公式得到的月租金与手算结果一致且 rent_derived=true（测试断言） | `$ runlog:assemble-tests#1` | `tests/test_criteria_02.py::test_c02_derivation` | ✅ covered |
| 3 | test_assertable | 承租企业与合同主体不一致时返回 LEASE_CONTRACT_COMPANY_MISMATCH（测试断言） | `$ runlog:assemble-tests#1` | `tests/test_criteria_03.py::test_c03_fixture_row_13_is_flagged` | ✅ covered |
| 4 | test_assertable | 合同台账未导入时返回 PREREQUISITE_MISSING | `$ runlog:assemble-tests#1` | `tests/test_criteria_04.py::test_c04_check_prerequisite_is_the_gate` | ✅ covered |
| 5 | test_assertable | 40 行虚构样例的预演结果与预期答案文件逐行一致 | `$ runlog:assemble-tests#1` | `tests/test_criteria_05.py::test_c05_aspects_match_expected` | ✅ covered |

## 凭证规则

1. 证据指针只接受两类：`$ runlog:NAME#INDEX`（真实执行过的命令，带进程启动证据且退出码 0）
   与 `<path>#<sha256 前缀>`（由真实运行的测试产出、并在 `gate_notes_manifest.json` 登记的文件）。
2. 测试节点名只从本次运行的 pytest 输出里读取；没有真实通过节点的验收标准一律 `MISSING`，
   并直接阻塞交付（不会出现在 `DELIVERY.json` 里）。
