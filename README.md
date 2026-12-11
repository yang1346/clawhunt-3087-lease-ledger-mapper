# 交付项目 — #3087 【S2-IMP-021】会员空间平台 · 租约台账映射器：空间单元编码、面积、租金与关联合同清洗

- 交付族：`mapper_reconcile`（导入映射器 + 查重/对账（列别名 → 目标对象））
- 套件来源：`Reusable_Tools/task_kits/mapper`
- 脚手架生成时间（UTC）：`2026-12-11T17:46:20Z`

## 1. 交付内容

| 目录 / 文件 | 说明 |
| --- | --- |
| `src/p3087/` | 业务实现（本单代码写在这里） |
| `tests/test_criteria.py` | pytest 用例；每条验收标准至少对应一个测试函数 |
| `fixtures/` | 虚构样例数据与预期答案文件 |
| `deliverable/` | 买家可见的交付树（README、产物、SHA256SUMS） |
| `evidence/` | 真实执行证据：RUNLOG、质量门禁报告、验收标准→证据表、DELIVERY.json |
| `solution/KIT_PROVENANCE.md` | 套件来源、提交号与逐文件哈希 |

验收标准（买家逐条核对的就是这些）：

- **#1**（test_assertable）至少 6 种单元编号写法规范化为同一编码（参数化测试）
- **#2**（test_assertable）只有单价时按公式得到的月租金与手算结果一致且 rent_derived=true（测试断言）
- **#3**（test_assertable）承租企业与合同主体不一致时返回 LEASE_CONTRACT_COMPANY_MISMATCH（测试断言）
- **#4**（test_assertable）合同台账未导入时返回 PREREQUISITE_MISSING
- **#5**（test_assertable）40 行虚构样例的预演结果与预期答案文件逐行一致

## 2. 如何运行

```bash
python -m pip install -r requirements.txt
python -m pytest -q
```

> 所有依赖均为本地纯 Python 包；运行与测试不需要任何网络访问，也不需要真实客户数据。

## 3. 如何测试

```bash
python -m pytest -q
python -m pytest -q tests/test_criteria.py
```

每条验收标准对应的测试名见 `PLAN.md` 第 5 节；`assemble` 阶段生成的
`evidence/CRITERIA_EVIDENCE.md` 会给出「验收标准编号 → 测试节点 → 运行记录条目」的可复核对应关系。

## 4. 已知边界

> 下面第一组是需要**逐条落实**的本单专属边界；其余是全局边界，已如实成立。

- 已知边界（本单）：写清接口桩覆盖了哪些外部依赖、哪些场景未实现、哪些阈值没有实测。
- 已知边界（本单）：写清与源文件格式的已知偏差（例如某列被忽略、某枚举值未收录）。
- 所有外部系统（CRM、员工目录、合同台账、数据库）均为**接口桩 / mock**，不连接任何真实客户系统。
- 样例数据全部为**虚构数据**；交付物中不出现客户名称，不含真实个人信息或企业信息。
- 证据只使用文本 / JSON / 日志，**不使用任何图像类证据**。
- 未跑过的测试不会出现在证据表里：没有真实证据的验收标准一律标记 `MISSING` 并阻塞交付。
- 生产环境性能指标（QPS / 并发 / 端到端时延）不在本单交付范围，除非本单明确要求并有实测记录。
