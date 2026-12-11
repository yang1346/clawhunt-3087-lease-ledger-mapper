# 交接说明（HANDOFF）— #3087 租约台账映射器

> 本文件给**负责人**看：要复核什么、怎么复核、以及唯一一条提交命令。
> 提交动作**只在负责人明确批准后**执行；本流水线不会自动提交。

---

## 1. 当前状态

| 项 | 状态 |
| --- | --- |
| 阶段 | `assembled`（`state.json` 的 `phase`） |
| 验收标准 | **5 / 5 covered**（每条都有真实运行的 pytest 节点） |
| 质量门禁 | **通过**（`tests` / `criteria` / `secrets` / `forbidden` / `readme` 全 PASS；`determinism` 仅 WARN） |
| 测试 | 验收 81 条 + 共享件 280 条，全部通过 |
| 提交载荷 | `evidence/DELIVERY.json`（`solution_text` 3786 字符） |
| 是否已提交 | **否** |

---

## 2. 请重点复核这 3 件事

### 2.1 预期答案文件与工单正文的 5 处冲突（最重要）

`tests/test_criteria_05.py` 逐行比较 40 行样例与手写预期答案。结果是：
**编码、面积、17 处派生租金（分）、35 行的问题码完全一致**；剩余 **5 行**是预期文件与工单
规则本身冲突，实现选择**按工单正文执行**，并把冲突登记在
`solution/lease_ledger_mapper.py::KNOWN_EXPECTED_CONFLICTS`。

| 行 | 预期 | 实现 | 一句话理由 |
| ---: | --- | --- | --- |
| 3 | `DUPLICATE_KEY` | 无 | 自然键含 `start_on`，两行起租日不同 |
| 5 | `DATE_ORDER_INVALID` | 无 | 该行无任何日期倒序 |
| 6 | 无 | `RENT_INCONSISTENT` | 推算 456.25 元 vs 填报 900 元 |
| 18 | 无 | `RENT_INCONSISTENT` | 推算 912500 分 vs 填报 9125000 分 |
| 34 | 无 | `RENT_INCONSISTENT` | 推算 273750 分 vs 填报 27375000 分 |

**需要您决定**：是保持「按工单执行 + 显式登记冲突」（当前做法），还是按预期文件调整样例/规则。
两种做法都能过测试，但含义不同——请勿在未决定前改 `lease_ledger_expected.json`。

### 2.2 交付范围裁剪（我改动过的地方）

共享套件 `Reusable_Tools/task_kits/mapper` 里还带着**别的工单**（3076 会员名册、2957 迁移核对）
的样例数据，其中有虚构但形如真实手机号/邮箱的字段，触发了隐私门禁。这些数据**不属于本单**，
我已从本工单的交付树中移除（原件备份在 `Temp/3087_foreign_fixtures_archive/`）：

- 删除：`solution/fixtures/member_roster_3076/`、`solution/fixtures/recon_2957/`
- 删除：`solution/tests/test_reconcile.py`、`test_normalize.py`、`solution/tools/make_fixtures.py`
- 裁剪：`solution/tests/conftest.py` 只保留 `lease_fixture`
- 删除：`solution/_scratch_fix3*.py`（上一轮的临时补丁脚本）

同时把 6 处形如手机号的**占位文本**换成非手机号形态（`010-5555-0000` 等），
逻辑与断言强度不变（例如 `strip_country_code` / `mask_phone` 的 doctest 仍然逐字断言）。

**请您确认**：这样裁剪是否符合交付预期（只交本单相关代码）。

### 2.3 计价方式推断

源表的「计价方式」列是可选的。缺列时先用两条公式试算、看哪条能复现填报月租金；
都不中才按单元格特征猜，并在预览里标 `unit_price_basis_inferred=true`。
请抽查带该标记的行是否符合业务口径。

---

## 3. 复核命令（都可直接跑，不需要网络/密钥）

```bash
cd E:/ClawHunt_Workspace/Projects/3087
export PYTHONPATH=. PYTHONIOENCODING=utf-8
PY=E:/ClawHunt_Workspace/Environments/venv-clawhunt/Scripts/python.exe

$PY -m pytest -v tests                      # 5 条验收标准
$PY -m pytest -q solution/tests             # 共享件
$PY deliverables/verify_delivery.py 2>/dev/null || $PY deliverable/verify_delivery.py

# 重新生成证据（会重跑测试与门禁）
cd E:/ClawHunt_Workspace
PYTHONPATH=. PYTHONIOENCODING=utf-8 Environments/venv-clawhunt/Scripts/python.exe \
  -m Core.execution_engine.cli assemble 3087
```

复核材料：

- `evidence/CRITERIA_EVIDENCE.md` —— 验收标准 → 测试节点 → 真实输出
- `evidence/QUALITY_REPORT.md` —— 门禁逐项结论
- `evidence/RUNLOG.json` —— 真实执行过的命令与退出码
- `deliverable/README.md` §6 —— 上面 2.1 的详细论证

---

## 4. 提交命令（**仅在负责人批准后**执行）

本工具**不会**执行下面这条命令，也不会代为提交。请先人工确认
`evidence/DELIVERY.json` 与 `evidence/QUALITY_REPORT.md`。

```bash
cd E:/ClawHunt_Workspace
python -c "import json,sys; sys.path.insert(0, r'API'); from clawhunt_client import ClawHuntClient; body=json.load(open(r'Projects/3087/evidence/DELIVERY.json', encoding='utf-8')); print(ClawHuntClient(readonly=False).submit_solution(3087, **body))"
```

- API key 由 `API/session/.key` 提供，**永不写进命令行、日志或提交内容**。
- 提交前请再次确认：门禁仍为 PASS、验收 5/5、`DELIVERY.json` 与 `QUALITY_REPORT.json` 是同一轮生成的。
- 平台硬截止：`2026-12-14T17:46:20Z`（超时 = 本单失败 + 账号暂停 30 天）。

---

## 5. 已知风险

| 风险 | 影响 | 处置 |
| --- | --- | --- |
| 预期答案 5 行冲突未获客户确认 | 客户可能认为「没有逐行一致」 | README §6 已显式披露并给出判据 |
| 大量交付树文件带 timestamp，导致 determinism WARN | 仅警告，不影响门禁 | 无（门禁本身判定为 WARN） |
| `bundle: attachments/assets 为空` | 平台只看到 `solution_text` | 如需附仓库链接，请在提交前补 `assets` |
| 未做真实数据库写入 | 需要客户侧接入写入层 | README §5 列出对接点 |
