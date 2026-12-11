# 租约台账映射器（LeaseLedgerMapper）— 交付说明

- 工单：`#3087`【S2-IMP-021】会员空间平台 · 租约台账映射器
- `source_type`：`lease_ledger`　目标对象：`lease`
- 运行环境：Python 3.11+（实测 3.13），零第三方运行时依赖（测试用 `pytest`）
- 数据：**全部为虚构样例**，不出现客户名称、真实企业或个人

---

## 1. 交付内容

| 文件 | 说明 |
| --- | --- |
| `solution/lease_ledger_mapper.py` | `LeaseLedgerMapper` 本体：联合清洗、自然键去重、`preview()` 预演 |
| `solution/unitcode.py` + `unit_code_rules.yaml` | 规则驱动的单元编码规范化（规则全部在 YAML，改写法不用改 Python） |
| `solution/rent.py` | 面积解析 / 单价 → 月租金派生（Decimal，四舍五入到分） |
| `solution/aliases.yaml` | 列名别名表（`lease_ledger` 组 + 枚举字典） |
| `solution/errors.py` | 问题码与 `IssueCollector`（`import_issue` 形状） |
| `solution/stubs.py` | 企业 / 合同台账桩件（对接 S2-CRM 的替换点） |
| `solution/fixtures/lease_ledger_3087/` | 40 行虚构样例 + 企业 + 合同 + **手写预期答案** |
| `solution/tests/` | 共享件单测（280 条） |
| `tests/test_criteria_01..05.py` | 五条验收标准的证据（81 条） |
| `evidence/` | `RUNLOG.json` / `QUALITY_REPORT.md` / `CRITERIA_EVIDENCE.md` / `DELIVERY.json` |

---

## 2. 字段对照表（源列 → 目标字段 → 清洗规则）

列名别名见 `aliases.yaml`；匹配前统一 NFKC、全角转半角、去空白、标点统一、英文大写。

| 目标字段（`lease`） | 来源列别名 | 清洗规则 |
| --- | --- | --- |
| `unit_code` | 单元编号、房号、工位号、位置、单元号 | 规则链规范化成 `F03-A005` / `B01-B001`；无法识别 ⇒ `UNIT_CODE_INVALID`，字段留空 |
| `floor` | 楼层 | 以规范编码推算的楼层为准（地下记为负数）；与源列矛盾 ⇒ `VALUE_OUT_OF_RANGE` |
| `unit_type` | 单元类型、类型 | 枚举映射：固定工位→`FIXED_DESK`、独立办公室→`PRIVATE_OFFICE`、流动工位→`FLEX_DESK`、会议室包月→`MEETING_ROOM`、仓储→`STORAGE`；未知值保留原文 |
| `area_sqm_x100` | 面积、建筑面积、使用面积 | 支持 `㎡ / 平 / 平方米 / m2` 后缀；×100 取整；`≤0` 或 `>5000` ㎡ ⇒ `AREA_OUT_OF_RANGE` |
| `desk_count` | 工位数、工位数量、席位数 | 整数 |
| `company_id` | 承租企业、承租方 | 经企业桩件按名称解析；解析不到 ⇒ `COMPANY_UNMATCHED` |
| `contract_id` | 关联合同编号、合同编号、合同号 | 必须存在于 committed 合同台账；否则 ⇒ `CONTRACT_UNMATCHED` |
| `start_on` / `end_on` | 起租日/到期日 等 | 解析成 `YYYY-MM-DD`；到期日早于起租日 ⇒ `DATE_ORDER_INVALID` |
| `monthly_rent_fen` | 月租金、月租 | 元 → **分**整数；有单价时见 §3 |
| `unit_price_fen` | 单价、租金单价 | 元 → 分整数 |
| `unit_price_basis` | 计价方式、单价口径 | `per_sqm_day`（元/㎡/天）/ `per_desk_month`（元/工位/月）；见 §3 推断规则 |
| `rent_derived` | —（派生） | 只有单价时 `true`；同时有填报月租金时 `false`（填报值优先） |
| `free_rent_months` | 免租期、免租月数 | 「免租2个月」「2个月」「0.5」→ 月数（允许 0.5） |
| `deposit_fen` | 押金 | 元 → 分 |
| `status` | 租约状态、状态 | 在租→`ACTIVE`、预定→`RESERVED`、已退租→`MOVED_OUT` |
| `moved_out_on` | 退租日期、退租日 | `已退租` 但缺退租日期 ⇒ `MOVED_OUT_DATE_MISSING`（**warning**，不阻塞） |

**自然键**：`unit_code + start_on`。重复运行 ⇒ 后续行记 `DUPLICATE_KEY`，**不写入**。

---

## 3. 租金公式与舍入

金额一律以**分**存整数，全程 `Decimal`，不碰 `float`。

| 计价方式 | 公式 | 舍入 |
| --- | --- | --- |
| 按平方米每天 `per_sqm_day` | `分/㎡/天 × 面积(㎡) × 365 ÷ 12` | 四舍五入（`ROUND_HALF_UP`）到分 |
| 按工位每月 `per_desk_month` | `分/工位/月 × 工位数` | 精确，无舍入 |

**工单算例**（AC2 实测）：`1.8 元/㎡/天` = `180 分/㎡/天`，面积 `45.5 ㎡`：

```
180 × 45.5 × 365 ÷ 12 = 249112.5  →  249113 分   （rent_derived = true）
```

**单价与月租金都有**时：填报值优先写入 `monthly_rent_fen`；两者相差 **> 100 分** ⇒ `RENT_INCONSISTENT`（warning）。派生值另存 `derivation_monthly_rent_fen` 供复核。

**计价方式为空**时（该列在源表里是可选的）按以下顺序判定：

1. 用两条公式分别试算，若**恰好只有一条**复现了填报月租金（±100 分），该口径即为事实，直接采用；
2. 否则看单元格特征：单价是 100–99999 元的整数、且工位数是正整数 ⇒ `per_desk_month`，否则 `per_sqm_day`，并在预览里标 `unit_price_basis_inferred=true` 供人工复核。

---

## 4. 问题码表

| 代码 | 级别 | 触发条件 |
| --- | --- | --- |
| `PREREQUISITE_MISSING` | error | 合同台账没有 committed 批次（整批中止，一行不落库） |
| `UNIT_CODE_INVALID` | error | 单元编号无法规范化 |
| `AREA_OUT_OF_RANGE` | error | 面积 ≤0 或 >5000 ㎡，或无法解析 |
| `CONTRACT_UNMATCHED` | error | 合同编号不在合同台账 |
| `LEASE_CONTRACT_COMPANY_MISMATCH` | error | 承租企业 ≠ 合同签约主体 |
| `COMPANY_UNMATCHED` | error | 承租企业解析不到既有企业档案 |
| `DUPLICATE_KEY` | error | 自然键 `unit_code + start_on` 重复 |
| `DATE_ORDER_INVALID` | error | 到期日早于起租日 |
| `VALUE_OUT_OF_RANGE` | error | 楼层与单元编码矛盾 / 日期无法解析 |
| `RENT_INCONSISTENT` | warning | 单价推算与填报月租金相差 > 100 分 |
| `MOVED_OUT_DATE_MISSING` | warning | `已退租` 但缺退租日期 |

---

## 5. 运行与测试

在项目根目录 `Projects/3087` 下执行（`$PY` 是 Python 解释器路径，按您的环境替换）：

```bash
PY=E:/ClawHunt_Workspace/Environments/venv-clawhunt/Scripts/python.exe
PYTHONPATH=.
PYTHONIOENCODING=utf-8
$PY -m pytest -q solution/tests
```
- 第一条：五条验收标准共 **81 条**（`tests/`）
- 第二条：共享件单测共 **280 条**（`solution/tests/`）

环境变量：仅需 `PYTHONPATH`（把 `solution/` 加进来）与 `PYTHONIOENCODING`（UTF-8）。
**不需要任何 API key、数据库连接或网络**——企业库与合同台账都是内存桩件。

### 可选：跑一次样例预演并与预期答案比对

```bash
$PY -m lease_ledger_mapper
```

（需在 `solution/` 目录下运行。）退出码：`0` = 逐行一致；`1` = 存在非预期差异
（会打印第一条）；`2` = 只剩第 6 节登记的 5 处「预期文件与工单正文冲突」的行。
**当前为 `2`，这是已知且有据可查的状态**，详见第 6 节。

### 对接点（替换桩件即为真实集成）

| 桩件方法 | 对应真实接口 |
| --- | --- |
| `CompanyRepoStub.resolve/find_by_name` | `GET /api/v2/crm/companies?name=...` |
| `CompanyRepoStub.find_by_uscc` | `GET /api/v2/crm/companies?uscc=...` |
| `ContractLedgerStub.has_committed_batch` | `GET /api/v2/contract-ledger/batches?status=committed` |
| `ContractLedgerStub.get_by_no` | `GET /api/v2/contract-ledger/contracts?no=...` |

---

## 6. 与预期答案文件的已知差异（请重点复核）

`fixtures/lease_ledger_3087/lease_ledger_expected.json` 是**手写**的预期答案。逐行比对结果：

- **40 行全部参与比对**；`unit_code`、`area_sqm_x100`、17 处派生月租金（**分**口径）、以及 35 行的全部问题码**完全一致**；
- 有 **5 行**的问题码与工单正文冲突。实现**按工单正文执行**，并把冲突登记在
  `lease_ledger_mapper.KNOWN_EXPECTED_CONFLICTS`（测试逐条断言「冲突集合恰好是这 5 行」，预期文件一旦改动测试立刻报红）：

| 行 | 单元 | 预期文件 | 实现（按工单） | 判据 |
| ---: | --- | --- | --- | --- |
| 3 | 三层A05 → F03-A005 | `DUPLICATE_KEY` | 无 | 自然键是 `unit_code + start_on`；本行起租 2026-02-01 ≠ 第 1 行 2026-01-01，**不构成重复** |
| 5 | 负一层B1 | `DATE_ORDER_INVALID` | 无 | 本行起租 2026-01-15 / 到期 2027-01-14，无倒序；预期自己的 note 也写「本行正常」 |
| 6 | B1层B2 | 无 | `RENT_INCONSISTENT` | 0.5 元/㎡/天 × 30 ㎡ × 365 ÷ 12 = 456.25 元，填报 900 元，差 443.75 元 > 1 元 |
| 18 | 9楼G2 | 无 | `RENT_INCONSISTENT` | 推算 912500 分，填报 91250 元 = 9125000 分，差 8212500 分 |
| 34 | 16楼P2 | 无 | `RENT_INCONSISTENT` | 推算 273750 分，填报 273750 元 = 27375000 分 |

另有 1 处纯书写差异：第 23 行预期写 `200 × 45 × 365 ÷ 12`，实现写 `200.0 × 45 × 365 ÷ 12`
（同一算式的不同写法，比对时按数值等价处理）。

> 说明：第 6/18/34 行的冲突根因是样例里的填报月租金与单价**不在同一量纲**（看起来是「元」被当成了「分」填进去）。若您确认这几行应以填报值为准、不告警，改一行配置即可（`MapperConfig.rent_tolerance_fen` 或样例数据），但那样会让「相差超过 100 分就告警」这条规则失效，所以我们保留工单口径并在此显式列出。

---

## 7. 诚实边界（没有做到 / 没有声称的）

1. **不声称对接真实系统**：企业库、合同台账均为内存桩件；真实联调不在本单范围。
2. **不声称覆盖全部真实写法**：单元编码规则链覆盖工单列举的写法（9 种参数化通过）与常见变体；真实客户数据若出现 `F-03-A-005`、`3#A5` 之类新写法，需在 `unit_code_rules.yaml` 加一条规则（不改 Python），**但本包没有真实数据做过回归**。
3. **计价方式推断是启发式**：源表缺「计价方式」列时按 §3 的顺序判定；无法判定的一律落到 `per_sqm_day` 并标 `unit_price_basis_inferred=true`，请人工复核该标记的行。
4. **未做数据库写入**：`to_target_rows()` 返回待写入的 `lease` 行，事务落库需接入您的 `import_batch` 写入层（本单范围只到 mapper + 预演）。
5. **不声称生产级性能**：样例仅 40 行，未做大规模压测，不给出 QPS。
6. **第 6 节列出的 5 行需要您的业务确认**：我们选择了「按工单正文执行并显式登记冲突」，而不是改预期文件让它通过。

## 测试与证据

- 测试位于项目源目录 `Projects/3087/tests/` 并已真实执行；每条验收标准对应的测试节点见 `PLAN.md` 第 5 节。
- 真实执行记录：项目 `evidence/RUNLOG.json`；逐条证据表：`evidence/CRITERIA_EVIDENCE.md`；质量门禁：`evidence/QUALITY_REPORT.md`。
- 交付树自校验：`python verify_delivery.py`（逐文件重算 sha256 并与 `SHA256SUMS` 比对）。
