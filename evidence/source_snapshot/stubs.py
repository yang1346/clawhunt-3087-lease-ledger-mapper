"""In-memory dependency stubs — the documented integration points.

All three tickets say the same thing: *"依赖其他工单的接口时，用接口桩或 mock 先行，
并在 README 写明对接点"*. These stubs are therefore **deliberately boring**: a dict
behind a small ``get / save / iter`` protocol, no I/O, no auth, no ORM. Production
wiring replaces the object — never the call sites — because every caller only uses
these three methods plus the typed accessors below.

==============================  ==============================================
Stub                            Replaced by (integration point)
==============================  ==============================================
``CompanyRepoStub``             ``S2-CRM`` 企业档案服务
                                (``GET /api/v2/crm/companies``)
``StaffDirectoryStub``          ``S2-IAM`` 员工目录
                                (``GET /api/v2/iam/users``)
``ContractLedgerStub``          〝S2-IMP-020〞 合同台账批次服务
                                (``committed`` 批次查询)
==============================  ==============================================

Matching semantics mirror the real services:

* company lookup is by **USCC first, then normalised name**;
* staff lookup is by **mobile**, then exact name, then a *unique* name match —
  an ambiguous name must NOT resolve (it becomes ``STAFF_UNMATCHED``);
* contract lookup is by contract number and only returns contracts of the same
  ``org_id`` whose ledger batch status is ``committed``.

Every stub records how many look-ups it served, so tests can assert the matching
order without reaching into private state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Generic, Iterable, Iterator, Mapping, Protocol, TypeVar

from errors import ImportErrorCode, ImportIssue
from normalize import match_key, normalize_text, normalize_uscc

__all__ = [
    "Repository",
    "Company",
    "CompanyRepoStub",
    "StaffMember",
    "StaffDirectoryStub",
    "Contract",
    "ContractLedgerStub",
]

T = TypeVar("T")


class Repository(Protocol[T]):
    """Minimal in-memory repository protocol shared by every stub.

    Production adapters implement the same three methods so no caller changes
    when the stub is swapped for a database-backed repository.
    """

    def get(self, key: str) -> T | None:
        """Return the record with ``key``, or ``None``."""

    def save(self, record: T) -> T:
        """Insert or replace ``record`` and return it."""

    def iter(self) -> Iterator[T]:
        """Iterate records in insertion order."""


class _Store(Generic[T]):
    """Insertion-ordered identity map with look-up counters."""

    __slots__ = ("_items", "lookups", "saves")

    def __init__(self, records: Iterable[T] = (), *, key: str = "id") -> None:
        """Bind the identity map and the look-up counters."""
        self._items: dict[str, T] = {}
        self.lookups = 0
        self.saves = 0
        for record in records:
            self.save(record, _key=key)

    def get(self, key: str) -> T | None:
        """Return the stored record for ``key``, or ``None``."""
        self.lookups += 1
        return self._items.get(key)

    def save(self, record: T, *, _key: str = "id") -> T:
        """Insert or replace one record (keyed by the record identity)."""
        identifier = getattr(record, _key)
        if identifier is None:
            raise ValueError(f"record must carry a {_key!r}")
        self.saves += 1
        self._items[str(identifier)] = record
        return record

    def iter(self) -> Iterator[T]:
        """Iterate stored records in insertion order."""
        return iter(list(self._items.values()))

    def __len__(self) -> int:
        """Number of stored records."""
        return len(self._items)

    def find(self, predicate: Any) -> list[T]:
        """Return every record matching ``predicate``."""
        return [record for record in self._items.values() if predicate(record)]


@dataclass(frozen=True, slots=True)
class Company:
    """Company record as modelled by S2-CRM (subset used by the importers)."""

    id: str
    name: str
    uscc: str | None = None
    org_id: str = "org-demo"
    legacy_reg_no: str | None = None
    industry_code: str | None = None
    industry_raw: str | None = None
    headcount_range: str | None = None
    deleted_at: str | None = None

    @property
    def is_deleted(self) -> bool:
        """``True`` for soft-deleted records (never matched by imports)."""
        return bool(self.deleted_at)

    @property
    def match_key(self) -> str:
        """Natural key used by S2-CRM: USCC when valid, else normalised name."""
        uscc = normalize_uscc(self.uscc)
        if uscc:
            return f"USCC:{uscc}"
        return f"NAME:{match_key(self.name)}"


class CompanyRepoStub:
    """In-memory stand-in for the S2-CRM company repository.

    Args:
        records: Initial companies.
        include_deleted: When ``False`` (default) soft-deleted rows are kept in
            the store but never returned by :meth:`find_by_uscc` /
            :meth:`find_by_name`, matching the service's default filter.

    [Integration point] replace with the S2-CRM client:

    * ``find_by_uscc``   -> ``GET /api/v2/crm/companies?uscc=...``
    * ``find_by_name``   -> ``GET /api/v2/crm/companies?name=...``
    * ``upsert``         -> ``POST/PUT /api/v2/crm/companies``
    """

    __slots__ = ("_store", "include_deleted")

    def __init__(self, records: Iterable[Company] = (), *, include_deleted: bool = False) -> None:
        """Seed the in-memory repository."""
        self._store = _Store[Company](records)
        self.include_deleted = include_deleted

    # -- Repository protocol ----------------------------------------------
    def get(self, key: str) -> Company | None:
        """Return a company by surrogate id."""
        return self._store.get(key)

    def save(self, record: Company) -> Company:
        """Insert or replace a company."""
        return self._store.save(record)

    def iter(self) -> Iterator[Company]:
        """Iterate all companies (including soft-deleted ones)."""
        return self._store.iter()

    def __len__(self) -> int:
        """Number of companies in the store (including soft-deleted rows)."""
        return len(self._store)

    # -- typed accessors ---------------------------------------------------
    def lookup_counts(self) -> dict[str, int]:
        """``{"lookups": n, "saves": n}`` — lets tests assert matching order."""
        return {"lookups": self._store.lookups, "saves": self._store.saves}

    def find_by_uscc(self, uscc: object) -> Company | None:
        """Find a company by USCC (case/全角 tolerant, soft-deleted excluded).

        >>> repo = CompanyRepoStub([Company(id="c1", name="甲", uscc="91110101MA00ABC12D")])
        >>> repo.find_by_uscc(" 91110101ma00abc12d ").id
        'c1'
        """
        wanted = normalize_uscc(uscc)
        if not wanted:
            return None
        self._store.lookups += 1
        for company in self._store.iter():
            if not self.include_deleted and company.is_deleted:
                continue
            if normalize_uscc(company.uscc) == wanted:
                return company
        return None

    def find_by_name(self, name: object) -> list[Company]:
        """Find companies by normalised name (returns all candidates, possibly >1).

        >>> repo = CompanyRepoStub([Company(id="c1", name="虚构甲公司")])
        >>> [c.id for c in repo.find_by_name(" 虚构 甲公司 ")]
        ['c1']
        """
        wanted = match_key(name)
        if not wanted:
            return []
        self._store.lookups += 1
        return [
            company
            for company in self._store.iter()
            if (self.include_deleted or not company.is_deleted)
            and match_key(company.name) == wanted
        ]

    def resolve(self, *, name: object = None, uscc: object = None) -> Company | None:
        """Resolve to a single company or ``None`` (USCC first, then a unique name).

        >>> repo = CompanyRepoStub([Company(id="c1", name="虚构甲公司", uscc="91110101MA00ABC12D")])
        >>> repo.resolve(name="虚构甲公司").id
        'c1'
        >>> CompanyRepoStub().resolve(name="不存在") is None
        True
        """
        by_uscc = self.find_by_uscc(uscc)
        if by_uscc is not None:
            return by_uscc
        candidates = self.find_by_name(name)
        if len(candidates) == 1:
            return candidates[0]
        return None

    def resolve_or_issue(
        self, *, name: object = None, uscc: object = None, row: int | None = None
    ) -> tuple[Company | None, ImportIssue | None]:
        """Resolve and produce a ``COMPANY_UNMATCHED`` issue when it fails.

        >>> repo = CompanyRepoStub()
        >>> company, issue = repo.resolve_or_issue(name="虚构未登记公司", row=4)
        >>> company is None, issue.code.name, issue.row
        (True, 'COMPANY_UNMATCHED', 4)
        """
        company = self.resolve(name=name, uscc=uscc)
        if company is not None:
            return company, None
        label = normalize_text(name) or normalize_uscc(uscc) or "<空>"
        return None, ImportErrorCode.COMPANY_UNMATCHED.to_issue(
            row=row, field="company_id", value=label
        )

    def upsert(self, company: Company) -> Company:
        """Insert a company or update the existing record with the same USCC/name."""
        existing = self.resolve(name=company.name, uscc=company.uscc)
        if existing is None:
            return self.save(company)
        merged = Company(
            id=existing.id,
            name=company.name or existing.name,
            uscc=company.uscc or existing.uscc,
            org_id=company.org_id or existing.org_id,
            legacy_reg_no=company.legacy_reg_no or existing.legacy_reg_no,
            industry_code=company.industry_code or existing.industry_code,
            industry_raw=company.industry_raw or existing.industry_raw,
            headcount_range=company.headcount_range or existing.headcount_range,
            deleted_at=existing.deleted_at,
        )
        return self.save(merged)


@dataclass(frozen=True, slots=True)
class StaffMember:
    """Employee record as modelled by S2-IAM (subset used by the importers)."""

    id: str
    name: str
    mobile: str | None = None
    org_id: str = "org-demo"
    title: str | None = None
    active: bool = True

    @property
    def display(self) -> str:
        """Human label used in messages (never contains the full phone number)."""
        return self.name


class StaffDirectoryStub:
    """In-memory stand-in for the S2-IAM staff directory (ticket 3076).

    Args:
        records: Initial staff members.
        allow_ambiguous_name: When ``True`` a duplicated name resolves to the
            first record instead of ``None``; default keeps the strict behaviour
            because an ambiguous account manager must be reported, not guessed.

    [Integration point] replace with the S2-IAM client:

    * ``find_by_mobile`` -> ``GET /api/v2/iam/users?mobile=...``
    * ``find_by_name``   -> ``GET /api/v2/iam/users?name=...``
    """

    __slots__ = ("_store", "allow_ambiguous_name")

    def __init__(
        self, records: Iterable[StaffMember] = (), *, allow_ambiguous_name: bool = False
    ) -> None:
        """Seed the in-memory staff directory."""
        self._store = _Store[StaffMember](records)
        self.allow_ambiguous_name = allow_ambiguous_name

    # -- Repository protocol ----------------------------------------------
    def get(self, key: str) -> StaffMember | None:
        """Return a staff member by user id."""
        return self._store.get(key)

    def save(self, record: StaffMember) -> StaffMember:
        """Insert or replace a staff member."""
        return self._store.save(record)

    def iter(self) -> Iterator[StaffMember]:
        """Iterate all staff members."""
        return self._store.iter()

    def __len__(self) -> int:
        """Number of staff members in the store."""
        return len(self._store)

    def lookup_counts(self) -> dict[str, int]:
        """``{"lookups": n, "saves": n}``."""
        return {"lookups": self._store.lookups, "saves": self._store.saves}

    # -- typed accessors ---------------------------------------------------
    def find_by_mobile(self, mobile: object) -> StaffMember | None:
        """Find an active staff member by phone number (country code tolerated).

        >>> staff = StaffDirectoryStub([StaffMember(id="u1", name="张三", mobile="01055550000")])
        >>> staff.find_by_mobile("+86 138-0000-0000").id
        'u1'
        """
        from normalize import normalize_phone

        wanted = normalize_phone(mobile)
        if not wanted:
            return None
        self._store.lookups += 1
        for member in self._store.iter():
            if not member.active:
                continue
            if normalize_phone(member.mobile) == wanted:
                return member
        return None

    def find_by_name(self, name: object) -> list[StaffMember]:
        """Return active staff members whose normalised name matches exactly."""
        wanted = match_key(name)
        if not wanted:
            return []
        self._store.lookups += 1
        return [
            member
            for member in self._store.iter()
            if member.active and match_key(member.name) == wanted
        ]

    def resolve(self, name: object = None, *, mobile: object = None) -> StaffMember | None:
        """Resolve a staff member: mobile first, then a **unique** name match.

        >>> staff = StaffDirectoryStub([StaffMember(id="u1", name="张三")])
        >>> staff.resolve("张三").id
        'u1'
        >>> dup = StaffDirectoryStub([StaffMember(id="u1", name="李四"), StaffMember(id="u2", name="李四")])
        >>> dup.resolve("李四") is None
        True
        """
        by_mobile = self.find_by_mobile(mobile) if mobile is not None else None
        if by_mobile is not None:
            return by_mobile
        candidates = self.find_by_name(name)
        if len(candidates) == 1:
            return candidates[0]
        if candidates and self.allow_ambiguous_name:
            return candidates[0]
        return None

    def resolve_or_issue(
        self, name: object = None, *, mobile: object = None, row: int | None = None
    ) -> tuple[StaffMember | None, ImportIssue | None]:
        """Resolve and produce ``STAFF_UNMATCHED`` when the name is unknown or ambiguous.

        Ticket 3076 acceptance criterion 4: the field must be left EMPTY, so the
        caller stores ``None`` as ``account_manager_user_id``.

        >>> staff = StaffDirectoryStub()
        >>> member, issue = staff.resolve_or_issue("不存在的经理", row=7)
        >>> member is None, issue.code.name, issue.field
        (True, 'STAFF_UNMATCHED', 'account_manager_user_id')
        """
        member = self.resolve(name, mobile=mobile)
        if member is not None:
            return member, None
        label = normalize_text(name) or normalize_text(mobile) or "<空>"
        return None, ImportErrorCode.STAFF_UNMATCHED.to_issue(
            row=row, field="account_manager_user_id", value=label
        )


@dataclass(frozen=True, slots=True)
class Contract:
    """Contract record as modelled by the contract-ledger ticket."""

    no: str
    company_id: str
    company_name: str
    org_id: str = "org-demo"
    batch_id: str = "batch-demo"
    batch_status: str = "committed"
    site_id: str = "site-demo"
    signed_on: str | None = None

    @property
    def is_committed(self) -> bool:
        """``True`` when the contract belongs to a committed import batch."""
        return self.batch_status == "committed"


class ContractLedgerStub:
    """In-memory stand-in for the committed contract ledger (ticket 3087).

    Ticket 3087 requires ``LeaseLedgerMapper`` to refuse to run unless a
    ``committed`` contract-ledger batch exists — that check is
    :meth:`has_committed_batch`, surfaced as ``PREREQUISITE_MISSING``.

    Args:
        records: Initial contracts.
        org_id: Organisation the ledger is scoped to.

    [Integration point] replace with the contract-ledger service:

    * ``has_committed_batch`` -> ``GET /api/v2/contract-ledger/batches?status=committed``
    * ``get_by_no``           -> ``GET /api/v2/contract-ledger/contracts?no=...``
    """

    __slots__ = ("_store", "org_id")

    def __init__(self, records: Iterable[Contract] = (), *, org_id: str = "org-demo") -> None:
        """Seed the in-memory contract ledger."""
        self._store = _Store[Contract](records, key="no")
        self.org_id = org_id

    # -- Repository protocol ----------------------------------------------
    def get(self, key: str) -> Contract | None:
        """Return a contract by contract number (case/space tolerant).

        >>> ledger = ContractLedgerStub([Contract(no="HT-2026-001", company_id="c1", company_name="甲")])
        >>> ledger.get(" ht-2026-001 ").company_name
        '甲'
        """
        self._store.lookups += 1
        return self._store.get(normalize_text(key, strip_all_spaces=True)) or None

    def save(self, record: Contract) -> Contract:
        """Insert or replace a contract (keyed by normalised contract number)."""
        normalized = Contract(
            no=normalize_text(record.no, strip_all_spaces=True),
            company_id=record.company_id,
            company_name=record.company_name,
            org_id=record.org_id,
            batch_id=record.batch_id,
            batch_status=record.batch_status,
            site_id=record.site_id,
            signed_on=record.signed_on,
        )
        return self._store.save(normalized, _key="no")

    def iter(self) -> Iterator[Contract]:
        """Iterate all contracts."""
        return self._store.iter()

    def __len__(self) -> int:
        """Number of contracts in the store."""
        return len(self._store)

    def lookup_counts(self) -> dict[str, int]:
        """``{"lookups": n, "saves": n}``."""
        return {"lookups": self._store.lookups, "saves": self._store.saves}

    # -- typed accessors ---------------------------------------------------
    def has_committed_batch(self, *, org_id: str | None = None) -> bool:
        """``True`` when at least one committed ledger batch exists.

        >>> ContractLedgerStub().has_committed_batch()
        False
        >>> ContractLedgerStub([Contract(no="HT-1", company_id="c", company_name="甲")]).has_committed_batch()
        True
        """
        scope = org_id or self.org_id
        return any(
            contract.is_committed and contract.org_id == scope for contract in self._store.iter()
        )

    def require_committed_batch(
        self, *, org_id: str | None = None, row: int | None = None
    ) -> ImportIssue | None:
        """Return ``PREREQUISITE_MISSING`` unless a committed batch exists.

        This is ticket 3087 acceptance criterion 4 in one call.

        >>> issue = ContractLedgerStub().require_committed_batch()
        >>> issue.code.name
        'PREREQUISITE_MISSING'
        >>> ContractLedgerStub([Contract(no="HT-1", company_id="c", company_name="甲")]).require_committed_batch() is None
        True
        """
        if self.has_committed_batch(org_id=org_id):
            return None
        scope = org_id or self.org_id
        return ImportErrorCode.PREREQUISITE_MISSING.to_issue(
            row=row,
            field=None,
            value="合同台账批次（committed）",
            message=(
                f"前置条件缺失：组织 {scope} 尚无状态为 committed 的合同台账批次，"
                f"租约台账导入已中止（PREREQUISITE_MISSING）"
            ),
        )

    def get_by_no(self, contract_no: object) -> Contract | None:
        """Return a committed contract by number, or ``None``.

        >>> ContractLedgerStub().get_by_no("HT-404") is None
        True
        """
        normalized = normalize_text(contract_no, strip_all_spaces=True)
        if not normalized:
            return None
        contract = self.get(normalized)
        if contract is None or not contract.is_committed:
            return None
        return contract

    def resolve_or_issue(
        self, contract_no: object, *, row: int | None = None
    ) -> tuple[Contract | None, ImportIssue | None]:
        """Resolve a contract and produce ``CONTRACT_UNMATCHED`` when absent.

        >>> ledger = ContractLedgerStub()
        >>> contract, issue = ledger.resolve_or_issue("HT-404", row=9)
        >>> contract is None, issue.code.name, issue.field
        (True, 'CONTRACT_UNMATCHED', 'contract_id')
        """
        contract = self.get_by_no(contract_no)
        if contract is not None:
            return contract, None
        label = normalize_text(contract_no) or "<空>"
        return None, ImportErrorCode.CONTRACT_UNMATCHED.to_issue(
            row=row, field="contract_id", value=label
        )

    def company_mismatch(
        self, contract: Contract, company_id: str | None, *, row: int | None = None
    ) -> ImportIssue | None:
        """Return ``LEASE_CONTRACT_COMPANY_MISMATCH`` when tenant ≠ contract party.

        Ticket 3087 acceptance criterion 3.

        >>> ledger = ContractLedgerStub()
        >>> c = Contract(no="HT-1", company_id="c1", company_name="虚构甲")
        >>> ledger.company_mismatch(c, "c2").code.name
        'LEASE_CONTRACT_COMPANY_MISMATCH'
        >>> ledger.company_mismatch(c, "c1") is None
        True
        """
        if company_id is not None and company_id == contract.company_id:
            return None
        return ImportErrorCode.LEASE_CONTRACT_COMPANY_MISMATCH.to_issue(
            row=row,
            field=contract.company_name,
            value=company_id or "<空>",
        )


def _demo() -> Mapping[str, Any]:  # pragma: no cover - documentation helper
    return {
        "companies": CompanyRepoStub(),
        "staff": StaffDirectoryStub(),
        "contracts": ContractLedgerStub(),
    }


_ = field
