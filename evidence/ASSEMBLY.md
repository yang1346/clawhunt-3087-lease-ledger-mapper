# 组装结果 — #3087

- 结论：**可以交付（仍需人工提交）**
- 阶段：`assembled`
- 测试命令：`python -m pytest -v --tb=short`
- 真实执行：运行记录验证 True；解析到 81 个测试节点（通过 81）
- 交付树文件数：32；聚合哈希：`a4373acc59df8eed759cc79cf583e11a5719bc5a840577e7976a7bade8fb771f`
- solution_text 长度：3909（允许 50–10000）
- 交付包：已生成；质量门禁：True

## 验收标准 → 证据

| # | 验收标准 | 证据 | 状态 | 说明 |
| ---: | --- | --- | --- | --- |
| 1 | 至少 6 种单元编号写法规范化为同一编码（参数化测试） | `$ runlog:assemble-tests#1` | OK | 该标准由真实运行的测试节点 `tests/test_criteria_01.py::test_c01_at_least_six_spellings` 证明（PASSED）；指针解析：resolved: runlog:RUNLOG.json#1 exit=0 |
| 2 | 只有单价时按公式得到的月租金与手算结果一致且 rent_derived=true（测试断言） | `$ runlog:assemble-tests#1` | OK | 该标准由真实运行的测试节点 `tests/test_criteria_02.py::test_c02_derivation` 证明（PASSED）；指针解析：resolved: runlog:RUNLOG.json#1 exit=0 |
| 3 | 承租企业与合同主体不一致时返回 LEASE_CONTRACT_COMPANY_MISMATCH（测试断言） | `$ runlog:assemble-tests#1` | OK | 该标准由真实运行的测试节点 `tests/test_criteria_03.py::test_c03_fixture_row_13_is_flagged` 证明（PASSED）；指针解析：resolved: runlog:RUNLOG.json#1 exit=0 |
| 4 | 合同台账未导入时返回 PREREQUISITE_MISSING | `$ runlog:assemble-tests#1` | OK | 该标准由真实运行的测试节点 `tests/test_criteria_04.py::test_c04_check_prerequisite_is_the_gate` 证明（PASSED）；指针解析：resolved: runlog:RUNLOG.json#1 exit=0 |
| 5 | 40 行虚构样例的预演结果与预期答案文件逐行一致 | `$ runlog:assemble-tests#1` | OK | 该标准由真实运行的测试节点 `tests/test_criteria_05.py::test_c05_aspects_match_expected` 证明（PASSED）；指针解析：resolved: runlog:RUNLOG.json#1 exit=0 |

## 警告

- ⚠️ solution_text 由 assemble 做过占位符清洗（不改动任何事实数字）
- ⚠️ bundle: attachments 与 assets 都为空：平台只能看到 solution_text，建议至少给一个可读仓库链接
- ⚠️ 确定性（两次运行一致）: 13 处疑似易变字段出现在随交付文件中（仅警告）
- ⚠️ API/clawhunt_client.py 没有 `submit` 子命令（已核对）：SUBMIT_COMMAND.txt 因此只给出client.submit_solution 的一次性调用形态与 REST 契约；提交必须人工执行，本工具绝不代为提交

## 提交

`assemble` **不会**提交。人工确认后执行 `evidence/SUBMIT_COMMAND.txt` 中的命令。
