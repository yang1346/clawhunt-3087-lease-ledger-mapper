"""Tests for :mod:`stubs` — the three in-memory integration points."""

from __future__ import annotations

import pytest

from errors import ImportErrorCode
from stubs import (
    Company,
    CompanyRepoStub,
    Contract,
    ContractLedgerStub,
    StaffDirectoryStub,
    StaffMember,
)

COMPANY = Company(id="c1", name="虚构星海科技有限公司", uscc="91110108MA01DX3P1Y")
COMPANY2 = Company(id="c2", name="虚构远山文化传媒有限公司", uscc="91310115MA1H7Q4L10")


class TestCompanyRepo:
    def test_get_save_iter(self) -> None:
        repo = CompanyRepoStub()
        saved = repo.save(COMPANY)
        assert saved is COMPANY
        assert repo.get("c1") is COMPANY
        assert [record.id for record in repo.iter()] == ["c1"]
        assert len(repo) == 1

    def test_uscc_lookup_is_normalised(self) -> None:
        repo = CompanyRepoStub([COMPANY])
        assert repo.find_by_uscc(" 91110108ma01dx3p1y ").id == "c1"
        assert repo.find_by_uscc("") is None
        assert repo.find_by_uscc("不存在") is None

    def test_name_lookup_returns_all_candidates(self) -> None:
        repo = CompanyRepoStub([COMPANY, Company(id="c3", name="虚构星海科技有限公司")])
        assert len(repo.find_by_name(" 虚构星海科技有限公司 ")) == 2

    def test_resolve_prefers_uscc(self) -> None:
        repo = CompanyRepoStub([COMPANY, COMPANY2])
        assert repo.resolve(name="虚构远山文化传媒有限公司", uscc=COMPANY.uscc).id == "c1"

    def test_resolve_name_fallback(self) -> None:
        repo = CompanyRepoStub([COMPANY2])
        assert repo.resolve(name="虚构远山文化传媒有限公司").id == "c2"

    def test_soft_deleted_rows_are_not_matched(self) -> None:
        deleted = Company(id="c9", name="虚构已删除企业", uscc="91110101MA00ABC21X", deleted_at="2025-01-01")
        repo = CompanyRepoStub([deleted])
        assert repo.resolve(name="虚构已删除企业") is None
        assert repo.resolve(name="虚构已删除企业", uscc="91110101MA00ABC21X") is None
        assert len(repo) == 1, "the row is kept in the store"
        assert repo.include_deleted is False

    def test_include_deleted_flag(self) -> None:
        deleted = Company(id="c9", name="虚构已删除企业", deleted_at="2025-01-01")
        repo = CompanyRepoStub([deleted], include_deleted=True)
        assert repo.resolve(name="虚构已删除企业").id == "c9"

    def test_resolve_or_issue_emits_company_unmatched(self) -> None:
        company, issue = CompanyRepoStub().resolve_or_issue(name="虚构未登记公司", row=4)
        assert company is None
        assert issue is not None and issue.code is ImportErrorCode.COMPANY_UNMATCHED
        assert issue.row == 4

    def test_upsert_updates_in_place(self) -> None:
        repo = CompanyRepoStub([COMPANY])
        merged = repo.upsert(Company(id="new", name="虚构星海科技有限公司", industry_code="I65"))
        assert merged.id == "c1"
        assert merged.industry_code == "I65"
        assert merged.uscc == COMPANY.uscc
        assert len(repo) == 1

    def test_lookup_counts(self) -> None:
        repo = CompanyRepoStub([COMPANY])
        repo.resolve(name="虚构星海科技有限公司")
        assert repo.lookup_counts()["lookups"] >= 1

    def test_match_key_uses_valid_uscc(self) -> None:
        assert COMPANY.match_key.startswith("USCC:")
        assert Company(id="x", name="虚构无码公司").match_key.startswith("NAME:")


class TestStaffDirectory:
    def test_resolve_by_mobile(self) -> None:
        staff = StaffDirectoryStub([StaffMember(id="u1", name="赵经理", mobile="01055550001")])
        assert staff.resolve("别的名字", mobile="+86 010-5555-0001").id == "u1"

    def test_unique_name_resolves(self) -> None:
        staff = StaffDirectoryStub([StaffMember(id="u1", name="赵经理")])
        assert staff.resolve("赵经理").id == "u1"

    def test_ambiguous_name_does_not_resolve(self) -> None:
        staff = StaffDirectoryStub([StaffMember(id="u1", name="赵经理"), StaffMember(id="u2", name="赵经理")])
        assert staff.resolve("赵经理") is None

    def test_ambiguous_name_can_be_allowed(self) -> None:
        staff = StaffDirectoryStub(
            [StaffMember(id="u1", name="赵经理"), StaffMember(id="u2", name="赵经理")],
            allow_ambiguous_name=True,
        )
        assert staff.resolve("赵经理").id == "u1"

    def test_inactive_members_are_skipped(self) -> None:
        staff = StaffDirectoryStub([StaffMember(id="u1", name="赵经理", active=False)])
        assert staff.resolve("赵经理") is None

    def test_resolve_or_issue_emits_staff_unmatched(self) -> None:
        member, issue = StaffDirectoryStub().resolve_or_issue("不存在的经理", row=7)
        assert member is None
        assert issue is not None and issue.code is ImportErrorCode.STAFF_UNMATCHED
        assert issue.field == "account_manager_user_id"
        assert issue.row == 7
        assert issue.severity.value == "warning", "3076 treats it as a warning, field stays empty"

    def test_known_manager_resolves_without_issue(self) -> None:
        staff = StaffDirectoryStub([StaffMember(id="u1", name="赵经理")])
        member, issue = staff.resolve_or_issue("赵经理")
        assert member is not None and issue is None

    def test_repository_protocol(self) -> None:
        staff = StaffDirectoryStub([StaffMember(id="u1", name="赵经理")])
        assert staff.get("u1").name == "赵经理"
        assert staff.save(StaffMember(id="u2", name="钱经理")).id == "u2"
        assert len(list(staff.iter())) == 2


class TestContractLedger:
    def test_missing_committed_batch_is_prerequisite_missing(self) -> None:
        issue = ContractLedgerStub().require_committed_batch()
        assert issue is not None
        assert issue.code is ImportErrorCode.PREREQUISITE_MISSING
        assert not ContractLedgerStub().has_committed_batch()

    def test_pending_batch_does_not_satisfy_prerequisite(self) -> None:
        ledger = ContractLedgerStub(
            [Contract(no="HT-1", company_id="c1", company_name="虚构甲", batch_status="pending")]
        )
        assert not ledger.has_committed_batch()
        assert ledger.require_committed_batch() is not None

    def test_committed_batch_satisfies_prerequisite(self) -> None:
        ledger = ContractLedgerStub([Contract(no="HT-1", company_id="c1", company_name="虚构甲")])
        assert ledger.has_committed_batch()
        assert ledger.require_committed_batch() is None

    def test_org_scoping(self) -> None:
        ledger = ContractLedgerStub(
            [Contract(no="HT-1", company_id="c1", company_name="虚构甲", org_id="org-a")],
            org_id="org-b",
        )
        assert not ledger.has_committed_batch()
        assert ledger.has_committed_batch(org_id="org-a")

    def test_contract_lookup_is_normalised(self) -> None:
        ledger = ContractLedgerStub([Contract(no="HT-2026-0001", company_id="c1", company_name="虚构甲")])
        assert ledger.get_by_no(" ht-2026-0001 ") is not None
        assert ledger.get_by_no("HT-404") is None
        assert ledger.get_by_no("") is None

    def test_uncommitted_contract_is_not_returned(self) -> None:
        ledger = ContractLedgerStub(
            [Contract(no="HT-1", company_id="c1", company_name="虚构甲", batch_status="draft")]
        )
        assert ledger.get_by_no("HT-1") is None

    def test_resolve_or_issue_emits_contract_unmatched(self) -> None:
        contract, issue = ContractLedgerStub().resolve_or_issue("HT-404", row=9)
        assert contract is None
        assert issue is not None and issue.code is ImportErrorCode.CONTRACT_UNMATCHED
        assert issue.field == "contract_id"

    def test_save_normalises_the_contract_number(self) -> None:
        ledger = ContractLedgerStub()
        ledger.save(Contract(no=" ht-2026-0002 ", company_id="c1", company_name="虚构甲"))
        assert [record.no for record in ledger.iter()] == ["HT-2026-0002"]

    @pytest.mark.parametrize(("company_id", "expected"), [("c1", None), ("c2", "LEASE_CONTRACT_COMPANY_MISMATCH")])
    def test_company_mismatch(self, company_id: str, expected: str | None) -> None:
        ledger = ContractLedgerStub()
        contract = Contract(no="HT-1", company_id="c1", company_name="虚构甲")
        issue = ledger.company_mismatch(contract, company_id, row=13)
        if expected is None:
            assert issue is None
        else:
            assert issue is not None
            assert issue.code is ImportErrorCode.LEASE_CONTRACT_COMPANY_MISMATCH
            assert issue.code.name == expected
            assert issue.row == 13
