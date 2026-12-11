"""AC3 — 承租企业与合同签约主体不一致时返回 ``LEASE_CONTRACT_COMPANY_MISMATCH``。

样例第 13 行（6楼E2）：承租企业「虚构星海科技有限公司」（C001），关联合同
``HT-2026-0002`` 的签约主体是「虚构远山文化传媒有限公司」（C002）。
"""

from __future__ import annotations

import pytest

from lease_ledger_mapper import LeaseLedgerMapper, load_fixture_directory
from stubs import Contract, ContractLedgerStub


def _row(**cells: object) -> dict[str, object]:
    base: dict[str, object] = {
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
    base.update(cells)
    return base


@pytest.fixture(scope="module")
def mapper() -> LeaseLedgerMapper:
    data = load_fixture_directory()
    return LeaseLedgerMapper(companies=data["companies"], contracts=data["contracts"])


def test_c03_lease_contract_company_mismatch(mapper: LeaseLedgerMapper) -> None:
    """承租企业与合同主体不一致 ⇒ 该行恰好返回 ``LEASE_CONTRACT_COMPANY_MISMATCH``。"""
    # 星海科技（C001）签的是 0001 号合同；这里挂到 0002（远山文化）上。
    preview = mapper.preview(
        [_row(承租企业="虚构星海科技有限公司", 关联合同编号="HT-2026-0002")], header_row=0
    )
    row = preview.rows[0]

    assert preview.issue_codes_for_row(row.row) == ["LEASE_CONTRACT_COMPANY_MISMATCH"]
    issue = preview.issues_for_row(row.row)[0]
    assert issue.severity.value == "error"
    # 企业解析与合同解析都成功，只是两者对不上。
    assert row.target["company_id"] == "C001"
    assert row.target["contract_id"] == "HT-2026-0002"


def test_c03_matching_parties_produce_no_issue(mapper: LeaseLedgerMapper) -> None:
    """主体一致时不得误报（同一企业 + 自己的合同）。"""
    preview = mapper.preview(
        [_row(承租企业="虚构星海科技有限公司", 关联合同编号="HT-2026-0001")], header_row=0
    )
    assert preview.issue_codes_for_row(preview.rows[0].row) == []


def test_c03_fixture_row_13_is_flagged(mapper: LeaseLedgerMapper) -> None:
    """40 行样例里，只有第 13 行触发该码，且行号精确。"""
    data = load_fixture_directory()
    preview = mapper.preview(data["rows"], header_row=0)
    flagged = [
        row.row
        for row in preview.rows
        if "LEASE_CONTRACT_COMPANY_MISMATCH" in preview.issue_codes_for_row(row.row)
    ]
    assert flagged == [13]


def test_c03_stub_level_contract(mapper: LeaseLedgerMapper) -> None:
    """桩件层同样按「合同签约主体」判定，而不是按名字模糊匹配。"""
    ledger = ContractLedgerStub(
        [Contract(no="HT-X", company_id="C001", company_name="虚构星海科技有限公司")]
    )
    contract = ledger.get_by_no("HT-X")
    assert contract is not None
    assert mapper.contracts.company_mismatch(contract, "C001") is None
    mismatch = mapper.contracts.company_mismatch(contract, "C002")
    assert mismatch is not None and mismatch.code.name == "LEASE_CONTRACT_COMPANY_MISMATCH"
