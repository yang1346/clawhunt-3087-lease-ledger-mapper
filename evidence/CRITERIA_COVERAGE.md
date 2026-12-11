# 验收标准 → 证据 覆盖报告 — 3087

- 验收标准条数：**5**
- 已附证据：**5**
- 未附证据：**0**
- 覆盖率：**100.0%**
- 分类统计：test_assertable=5

## 映射表（买家逐条核对的就是这张表）

| # | 类型 | 验收标准 | 证据 |
| ---: | --- | --- | --- |
| 1 | test_assertable | 至少 6 种单元编号写法规范化为同一编码（参数化测试） | `$ runlog:assemble-tests#1` |
| 2 | test_assertable | 只有单价时按公式得到的月租金与手算结果一致且 rent_derived=true（测试断言） | `$ runlog:assemble-tests#1` |
| 3 | test_assertable | 承租企业与合同主体不一致时返回 LEASE_CONTRACT_COMPANY_MISMATCH（测试断言） | `$ runlog:assemble-tests#1` |
| 4 | test_assertable | 合同台账未导入时返回 PREREQUISITE_MISSING | `$ runlog:assemble-tests#1` |
| 5 | test_assertable | 40 行虚构样例的预演结果与预期答案文件逐行一致 | `$ runlog:assemble-tests#1` |

## 全部标准均已附证据 ✅
