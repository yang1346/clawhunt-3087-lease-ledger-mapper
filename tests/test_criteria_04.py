"""AC4 — 合同台账未导入（无 committed 批次）时返回 ``PREREQUISITE_MISSING``。

工单原话：「前置条件：已有 committed 的合同台账批次，否则返回 PREREQUISITE_MISSING」。
这里断言的是 **mapper 整体**的行为：一旦前置条件缺失，预览立即中止，
一行都不落库，并且返回的第一条问题就是 ``PREREQUISITE_MISSING``。
"""

from __future__ import annotations

import pytest

from lease_ledger_mapper import LeaseLedgerMapper, load_fixture_directory
from stubs import Contract, ContractLedgerStub


def _row() -> dict[str, object]:
    return {
        "单元编号": "3楼A5",
        "单元类型": "独立办公室",
        "面积": "45.5",
        "工位数": 5,
        "承租企业": "虚构星海科技有限公司",
        "关联合同编号": "HT-2026-0001",
        "起租日": "2026-01-01",
        "到期日": "2026-12-31",
        "月租金": "19600",
        "租约状态": "在租",
    }


@pytest.fixture(scope="module")
def fixture_data() -> dict:
    return load_fixture_directory()


def test_c04_prerequisite_missing(fixture_data: dict) -> None:
    """空合同台账 ⇒ ``blocked_by_prerequisite`` 且问题码为 ``PREREQUISITE_MISSING``。"""
    mapper = LeaseLedgerMapper(
        companies=fixture_data["companies"], contracts=ContractLedgerStub()
    )
    preview = mapper.preview(fixture_data["rows"], header_row=0)

    assert preview.blocked_by_prerequisite is True
    assert len(preview.prerequisite_issues) == 1
    assert preview.prerequisite_issues[0].code.name == "PREREQUISITE_MISSING"
    # 一行都不落库：没有清洗结果，也没有后续逐行问题。
    assert preview.write_rows == []
    assert len(preview.rows) == 0
    assert preview.issues.count_by_code().get("PREREQUISITE_MISSING") == 1


def test_c04_check_prerequisite_is_the_gate(fixture_data: dict) -> None:
    """``check_prerequisite()`` 是 AC4 的单点入口。"""
    blocked = LeaseLedgerMapper(companies=fixture_data["companies"], contracts=ContractLedgerStub())
    issue = blocked.check_prerequisite()
    assert issue is not None and issue.code.name == "PREREQUISITE_MISSING"
    assert issue.severity.value == "error"

    ready = LeaseLedgerMapper(
        companies=fixture_data["companies"], contracts=fixture_data["contracts"]
    )
    assert ready.check_prerequisite() is None


def test_c04_only_committed_batch_satisfies(fixture_data: dict) -> None:
    """pending / draft 批次不算 committed，仍然拒绝开工。"""
    pending = ContractLedgerStub(
        [Contract(no="HT-2026-0001", company_id="C001", company_name="虚构星海科技有限公司",
                  batch_status="pending")]
    )
    mapper = LeaseLedgerMapper(companies=fixture_data["companies"], contracts=pending)
    preview = mapper.preview([_row()], header_row=0)
    assert preview.blocked_by_prerequisite is True
    assert preview.rows == []


def test_c04_other_org_batch_does_not_count(fixture_data: dict) -> None:
    """批次属于别的组织时同样缺失（org 隔离）。"""
    other_org = ContractLedgerStub(
        [Contract(no="HT-2026-0001", company_id="C001", company_name="虚构星海科技有限公司",
                  org_id="org-other")],
        org_id="org-other",
    )
    mapper = LeaseLedgerMapper(companies=fixture_data["companies"], contracts=other_org)
    assert mapper.check_prerequisite() is not None


def test_c04_committed_batch_lets_import_run(fixture_data: dict) -> None:
    """有 committed 批次时正常清洗 40 行（对照：AC4 不是把所有导入都拒掉）。"""
    mapper = LeaseLedgerMapper(
        companies=fixture_data["companies"], contracts=fixture_data["contracts"]
    )
    preview = mapper.preview(fixture_data["rows"], header_row=0)
    assert preview.blocked_by_prerequisite is False
    assert preview.source_rows == 40
    assert len(preview.write_rows) == 39  # 只有自然键重复那行被拦下
