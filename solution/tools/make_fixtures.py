"""Fixture generator for the mapper delivery kit (build-time only).

Every expected-answer file is written from **hand-specified expectations** in this
script — never by running the modules under test — so the pytest suite is a real
check rather than a snapshot of whatever the code currently does.

Usage (idempotent, rewrites ``fixtures/``)::

    python tools/make_fixtures.py

All company names are obviously fictional ("虚构…"), phones use the reserved-ish
``138xxxx`` range with clearly synthetic tails, and USCC values are structurally
valid GB 32100-2015 codes built from invented prefixes.
"""

from __future__ import annotations

import csv
import json
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"

USCC_ALPHABET = "0123456789ABCDEFGHJKLMNPQRTUWXY"

PREFIX_STEMS = [
    "91110108MA01ZX3P1",
    "91310115MA1H7Q4L1",
    "91440300MA5FHG2X1",
    "91120116MA06YQW31",
    "91330106MA2CFKJ11",
    "91370202MA3CZX8W1",
    "91320505MA1MK7QL1",
    "91440605MA51YQ2N1",
    "91330108MA2GXJ8P1",
    "91110111MA01WQ7T1",
    "91310000MA1K3CDH1",
    "91500105MA5U2FKJ1",
    "91130108MA07CPE41",
    "91120110MA05XT6Y1",
    "91220000MA14XZ7C",
    "91110105MA02K8Y21",
    "91130100MA07B3ZT1",
    "91320102MA1MB2NC1",
    "91510100MA6B0T5R1",
    "91110101MA00ABC11",
    "91310000MA1FL2XB1",
    "91110108MA01ZX3Q1",
    "91330106MA2CFKJ21",
    "91440300MA5FHG2Y1",
    "91120116MA06YQW41",
    "91370202MA3CZX8X1",
    "91320505MA1MK7QM1",
    "91110111MA01WQ7U1",
    "91310000MA1K3CDJ1",
    "91500105MA5U2FKK1",
    "91130108MA07CPE51",
    "91120110MA05XT6W1",
    "91220000MA14XZ8Q",
    "91110105MA02K8Y31",
    "91130100MA07B3ZU1",
    "91320102MA1MB2ND1",
    "91510100MA6B0T5Q1",
    "91110101MA00ABC21",
    "91310000MA1FL2XC1",
    "91440300MA5FHG3A1",
]
WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)


def uscc(prefix17: str) -> str:
    """Complete a 17-char USCC prefix with its GB 32100-2015 check character."""
    prefix = prefix17.upper()
    if len(prefix) != 17 or any(ch not in USCC_ALPHABET for ch in prefix):
        raise ValueError(f"bad USCC prefix: {prefix}")
    total = sum(USCC_ALPHABET.index(ch) * w for ch, w in zip(prefix, WEIGHTS))
    return prefix + USCC_ALPHABET[(31 - total % 31) % 31]


def uscc_stem(index: int) -> str:
    """Return a deterministic, alphabet-clean 17-character USCC prefix."""
    stem = PREFIX_STEMS[index % len(PREFIX_STEMS)].upper()
    if len(stem) < 17:
        stem = (stem + "1" * (17 - len(stem)))[:17]
    if any(ch not in USCC_ALPHABET for ch in stem):
        raise ValueError(f"stem {stem!r} contains an illegal USCC character")
    return stem


def write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for row in rows:
            writer.writerow(row)


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# 3076 — member roster
# ---------------------------------------------------------------------------
ROSTER_HEADER = [
    "企业名称", "统一社会信用代码", "会员等级", "入会日期", "到期日期", "会员状态",
    "工位号", "所属行业", "企业人数", "联系人", "职务", "手机", "邮箱", "微信号",
    "客户经理", "备注", "导入日期",
]

_ROSTER_SEEDS = {
    "虚构星海科技有限公司": "91110108MA01DX3P1",
    "虚构远山文化传媒有限公司": "91310115MA1H7Q4L1",
    "虚构青禾智能装备有限公司": "91440300MA5FHG2X1",
    "虚构北辰供应链管理有限公司": "91120116MA06YQW31",
    "虚构听澜设计事务所有限公司": "91330106MA2CFKJ11",
    "虚构云杉教育咨询有限公司": "91370202MA3CDX8W1",
    "虚构临川医疗器械有限公司": "91320505MA1MK7QL1",
    "虚构沐阳新能源有限公司": "91440605MA51YQ2N1",
    "虚构白鹭餐饮管理有限公司": "91330108MA2GXJ8P1",
    "虚构鸿声半导体有限公司": "91110111MA01WQ7T1",
    "虚构合川物流服务有限公司": "91310000MA1K3CDH1",
    "虚构清野生物技术有限公司": "91500105MA5U2FKJ1",
    "虚构知味食品有限公司": "91130108MA07CPE41",
    "虚构翎羽服饰有限公司": "91120110MA05XT6Y1",
    "虚构山海软件服务有限公司": "91220000MA14XD7C1",
    "虚构绸缪咨询有限公司": "91110105MA02K8Y21",
    "虚构禾丰农业科技有限公司": "91130100MA07B3DT1",
    "虚构望舒数字营销有限公司": "91320102MA1MB2NC1",
    "虚构沧澜水务工程有限公司": "91510100MA6B0T5R1",
    "虚构拾光会展服务有限公司": "91110101MA00ABC11",
    "虚构临江机械制造有限公司": "91310000MA1FL2XB1",
    "虚构慕云建筑设计有限公司": "91110108MA01DX3Q1",
    "虚构沁园环境治理有限公司": "91330106MA2CFKJ21",
    "虚构陌上文旅发展有限公司": "91440300MA5FHG2Y1",
    "虚构九章数据科技有限公司": "91120116MA06YQW41",
    "虚构采薇花艺有限公司": "91370202MA3CDX8X1",
    "虚构棠棣供应链金融有限公司": "91320505MA1MK7QM1",
    "虚构松间智能机器人有限公司": "91110111MA01WQ7U1",
    "虚构宁泊物业服务有限公司": "91310000MA1K3CDJ1",
    "虚构鹿鸣教育培训有限公司": "91500105MA5U2FKK1",
    "虚构云杉教育咨询有限公司备用": "91130108MA07CPE51",
    "虚构橹声船务代理有限公司": "91120110MA05XT6W1",
    "虚构 appliqué 设计工作室": "91220000MA14XD8Q1",
    "虚构麓山健康管理有限公司": "91110105MA02K8Y31",
    "虚构澜沧商贸有限公司": "91130100MA07B3DU1",
    "虚构胡杨木业有限公司": "91320102MA1MB2ND1",
    "虚构扶摇航空服务有限公司": "91510100MA6B0T5Q1",
    "虚构归墟网络技术有限公司": "91110101MA00ABC21",
}

#: ``{company name: 18-char USCC}`` built from the seeds above.
ROSTER_USCC: dict[str, str] = {name: uscc(seed) for name, seed in _ROSTER_SEEDS.items()}

#: One deliberately corrupted code (illegal ``I``) used to exercise the
#: "invalid USCC falls back to the company-name natural key" path.
BROKEN_USCC = "91110101MA00ABC2I"

#: Rows are hand-written; the expectation for each row is listed separately below.
ROSTER_ROWS: list[list[object]] = [
    ["虚构星海科技有限公司", ROSTER_USCC["虚构星海科技有限公司"], "金牌会员", "2024-03-01", "2026-12-31", "有效", "3楼A5", "软件和信息技术服务业", "56人", "李世杰", "CEO", "13800000001", "li@example.invalid", "li_fake", "赵经理", "重点客户", "2025-01-15"],
    ["虚构远山文化传媒有限公司", ROSTER_USCC["虚构远山文化传媒有限公司"], "普通会员", "2023-07-15", "2025-06-30", "有效", "3楼A6", "文化、体育和娱乐业", "30", "王敏", "制片人", "13800000002", "wang@example.invalid", "wang_fake", "赵经理", "", "2025-01-15"],
    ["虚构青禾智能装备有限公司", ROSTER_USCC["虚构青禾智能装备有限公司"], "白金会员", "2025-01-02", "2026-01-01", "有效", "5楼B12", "制造业", "200人以上", "陈曦/孙悦", "总监/经理", "13800000003/13800000004", "chen@example.invalid", "chen_fake", "钱经理", "两人对接", "2025-01-15"],
    ["虚构北辰供应链管理有限公司", ROSTER_USCC["虚构北辰供应链管理有限公司"], "银牌会员", "2022-11-20", "2024-11-19", "", "8楼C3", "交通运输、仓储和邮政业", "一百二十", "周航", "运营负责人", "13800000005", "", "", "赵经理", "状态留空", "2025-01-15"],
    ["虚构听澜设计事务所有限公司", ROSTER_USCC["虚构听澜设计事务所有限公司"], "青铜会员", "2024-02-01", "2025-01-31", "暂停", "", "专业技术服务业", "8", "吴桐", "主理人", "13800000006", "wu@example.invalid", "wu_fake", "不存在的经理", "", "2025-01-15"],
    ["虚构云杉教育咨询有限公司", "", "金牌会员", "2024-05-06", "2026-05-05", "有效", "2楼D1", "教育", "45", "郑楠", "校长助理", "13800000007", "zheng@example.invalid", "", "赵经理", "信用代码留空", "2025-01-15"],
    ["虚构临川医疗器械有限公司", ROSTER_USCC["虚构云杉教育咨询有限公司"], "普通会员", "2023-03-18", "2025-03-17", "已过期", "6楼E2", "卫生和社会工作", "120-200", "冯岚", "市场总监", "13800000008", "feng@example.invalid", "feng_fake", "钱经理", "", "2025-01-15"],
    ["虚构沐阳新能源有限公司", ROSTER_USCC["虚构临川医疗器械有限公司"], "金牌会员", "2024-09-01", "2026-08-31", "有效", "9楼F4", "电力、热力生产和供应业", "300", "许晴", "总经理", "+8613800000009", "xu@example.invalid", "xu_fake", "赵经理", "手机带国家码", "2025-01-15"],
    ["虚构白鹭餐饮管理有限公司", ROSTER_USCC["虚构沐阳新能源有限公司"], "普通会员", "2021-04-10", "2022-04-09", "流失", "1楼A0", "住宿和餐饮业", "60", "何川", "店长", "138 0000 0010", "", "", "钱经理", "", "2025-01-15"],
    ["虚构鸿声半导体有限公司", ROSTER_USCC["虚构白鹭餐饮管理有限公司"], "白金会员", "2025-06-01", "2027-05-31", "预定", "11楼G7", "计算机、通信和其他电子设备制造业", "1000", "罗一鸣", "副总经理", "13800000011", "luo@example.invalid", "luo_fake", "赵经理", "新签约", "2025-01-15"],
    ["虚构合川物流服务有限公司", ROSTER_USCC["虚构鸿声半导体有限公司"], "银牌会员", "2023-01-01", "2024-12-31", "", "7楼H8", "道路运输业", "88人", "邵洁", "调度经理", "13800000012", "shao@example.invalid", "", "钱经理", "到期日已过", "2025-01-15"],
    ["虚构清野生物技术有限公司", ROSTER_USCC["虚构合川物流服务有限公司"], "金牌会员", "2024-11-11", "2026-11-10", "有效", "4楼J5", "研究和试验发展", "25", "马骁/", "研究员", "13800000013/13800000014", "ma@example.invalid", "", "赵经理", "联系人分隔符结尾", "2025-01-15"],
    ["虚构知味食品有限公司", ROSTER_USCC["虚构清野生物技术有限公司"], "普通会员", "2022-08-08", "2023-08-07", "已过期", "2楼K6", "农副食品加工业", "", "黄丽", "采购经理", "13800000015", "huang@example.invalid", "huang_fake", "不存在的经理", "人数留空", "2025-01-15"],
    ["虚构翎羽服饰有限公司", ROSTER_USCC["虚构知味食品有限公司"], "青铜会员", "2025-02-14", "2026-02-13", "有效", "5楼L9", "纺织服装、服饰业", "12", "曹阳", "设计总监", "13800000016", "", "cao_fake", "钱经理", "", "2025-01-15"],
    ["虚构山海软件服务有限公司", ROSTER_USCC["虚构山海软件服务有限公司"], "金牌会员", "2023-10-01", "2025-09-30", "有效", "3楼A7", "软件和信息技术服务业", "150", "程曦", "技术总监", "13800000017", "cheng@example.invalid", "cheng_fake", "赵经理", "", "2025-01-15"],
    ["虚构绸缪咨询有限公司", ROSTER_USCC["虚构绸缪咨询有限公司"], "普通会员", "2024-12-01", "2025-11-30", "有效", "", "商务服务业", "6", "戴宁", "合伙人", "13800000018", "dai@example.invalid", "", "钱经理", "工位号留空", "2025-01-15"],
    ["虚构禾丰农业科技有限公司", ROSTER_USCC["虚构禾丰农业科技有限公司"], "银牌会员", "2023-06-06", "2024-06-05", "流失", "1楼B2", "农业", "70", "石磊", "总经理", "13800000019", "", "shi_fake", "赵经理", "", "2025-01-15"],
    ["虚构望舒数字营销有限公司", ROSTER_USCC["虚构望舒数字营销有限公司"], "金牌会员", "2025-01-10", "2027-01-09", "有效", "8楼C8", "互联网和相关服务", "200", "严雪/郑好", "商务总监/客户执行", "13800000020/13800000021", "yan@example.invalid", "yan_fake", "钱经理", "双联系人", "2025-01-15"],
    ["虚构沧澜水务工程有限公司", ROSTER_USCC["虚构沧澜水务工程有限公司"], "普通会员", "", "", "", "6楼E9", "水的生产和供应业", "130", "范星", "项目经理", "13800000022", "", "", "赵经理", "入会与到期均留空", "2025-01-15"],
    ["虚构拾光会展服务有限公司", ROSTER_USCC["虚构拾光会展服务有限公司"], "白金会员", "2024-04-01", "2026-03-31", "有效", "10楼M1", "会议、展览及相关服务", "40", "简洁", "项目总监", "13800000023", "jian@example.invalid", "jian_fake", "钱经理", "", "2025-01-15"],
    ["虚构临江机械制造有限公司", ROSTER_USCC["虚构临江机械制造有限公司"], "银牌会员", "2022-02-02", "2023-02-01", "已过期", "7楼H2", "通用设备制造业", "260", "唐皓", "厂长", "13800000024", "", "", "赵经理", "", "2025-01-15"],
    ["虚构慕云建筑设计有限公司", ROSTER_USCC["虚构慕云建筑设计有限公司"], "普通会员", "2025-03-03", "2026-03-02", "有效", "4楼N3", "专业技术服务业", "18", "袁一", "合伙人", "13800000025", "yuan@example.invalid", "yuan_fake", "钱经理", "", "2025-01-15"],
    ["虚构沁园环境治理有限公司", ROSTER_USCC["虚构沁园环境治理有限公司"], "金牌会员", "2023-09-09", "2025-09-08", "有效", "9楼P4", "生态保护和环境治理业", "75", "汤米", "运营总监", "13800000026", "", "", "赵经理", "", "2025-01-15"],
    ["虚构陌上文旅发展有限公司", ROSTER_USCC["虚构山海软件服务有限公司"], "青铜会员", "2024-01-20", "2025-01-19", "流失", "1楼Q5", "旅游业", "35", "殷桃", "渠道经理", "13800000027", "yin@example.invalid", "yin_fake", "钱经理", "信用代码与山海软件重复", "2025-01-15"],
    ["虚构九章数据科技有限公司", ROSTER_USCC["虚构九章数据科技有限公司"], "白金会员", "2025-05-05", "2027-05-04", "有效", "12楼R6", "软件和信息技术服务业", "180", "阮清", "首席数据官", "13800000028", "ruan@example.invalid", "ruan_fake", "赵经理", "", "2025-01-15"],
    ["虚构采薇花艺有限公司", ROSTER_USCC["虚构采薇花艺有限公司"], "普通会员", "2023-08-15", "2024-08-14", "已过期", "1楼S7", "零售业", "5", "花晓", "主理人", "13800000029", "", "hua_fake", "钱经理", "", "2025-01-15"],
    ["虚构棠棣供应链金融有限公司", ROSTER_USCC["虚构棠棣供应链金融有限公司"], "金牌会员", "2024-06-06", "2026-06-05", "有效", "6楼T8", "货币金融服务", "95", "路程", "风控总监", "13800000030", "lu@example.invalid", "", "赵经理", "", "2025-01-15"],
    ["虚构松间智能机器人有限公司", ROSTER_USCC["虚构松间智能机器人有限公司"], "白金会员", "2025-07-01", "2027-06-30", "有效", "11楼U9", "专用设备制造业", "420", "洪波", "研发总监", "13800000031", "hong@example.invalid", "hong_fake", "钱经理", "", "2025-01-15"],
    ["虚构宁泊物业服务有限公司", ROSTER_USCC["虚构宁泊物业服务有限公司"], "普通会员", "2022-12-12", "2023-12-11", "流失", "2楼V1", "房地产业", "140", "丁香", "项目经理", "13800000032", "", "", "赵经理", "", "2025-01-15"],
    ["虚构鹿鸣教育培训有限公司", ROSTER_USCC["虚构鹿鸣教育培训有限公司"], "银牌会员", "2024-03-15", "2025-03-14", "有效", "2楼W2", "教育", "22", "米可", "课程总监", "13800000033", "mi@example.invalid", "mi_fake", "钱经理", "", "2025-01-15"],
    ["虚构橹声船务代理有限公司", ROSTER_USCC["虚构橹声船务代理有限公司"], "金牌会员", "2023-05-20", "2025-05-19", "已过期", "7楼X3", "水上运输业", "60", "盖峰", "总经理", "13800000034", "", "", "赵经理", "", "2025-01-15"],
    ["虚构 appliqué 设计工作室", ROSTER_USCC["虚构 appliqué 设计工作室"], "普通会员", "2025-04-01", "2026-03-31", "有效", "4楼Y4", "专业技术服务业", "3", "佘一诺", "设计师", "13800000035", "she@example.invalid", "", "钱经理", "英文名含全角字符", "2025-01-15"],
    ["虚构麓山健康管理有限公司", ROSTER_USCC["虚构麓山健康管理有限公司"], "金牌会员", "2024-10-10", "2026-10-09", "有效", "6楼Z5", "健康服务", "48", "翟翔", "院长助理", "13800000036", "zhai@example.invalid", "zhai_fake", "赵经理", "", "2025-01-15"],
    ["虚构澜沧商贸有限公司", ROSTER_USCC["虚构澜沧商贸有限公司"], "青铜会员", "2021-01-01", "2022-01-01", "已过期", "", "批发业", "16", "简柏", "业务经理", "13800000037", "", "", "钱经理", "工位号留空", "2025-01-15"],
    ["虚构胡杨木业有限公司", ROSTER_USCC["虚构胡杨木业有限公司"], "普通会员", "2023-11-11", "2024-11-10", "已过期", "8楼C9", "木材加工业", "110", "柴郡", "厂长", "13800000038", "", "chai_fake", "赵经理", "", "2025-01-15"],
    ["虚构扶摇航空服务有限公司", ROSTER_USCC["虚构扶摇航空服务有限公司"], "白金会员", "2025-08-08", "2027-08-07", "有效", "12楼R9", "航空运输业", "620", "娄山", "商务总监", "13800000039", "lou@example.invalid", "", "钱经理", "", "2025-01-15"],
    ["虚构归墟网络技术有限公司", BROKEN_USCC, "金牌会员", "2024-07-07", "2026-07-06", "有效", "5楼L2", "互联网和相关服务", "88", "游琪", "技术合伙人", "13800000040", "you@example.invalid", "you_fake", "赵经理", "", "2025-01-15"],
]

# ---------------------------------------------------------------------------
# 3087 — lease ledger
# ---------------------------------------------------------------------------
LEASE_HEADER = [
    "单元编号", "楼层", "单元类型", "面积", "工位数", "承租企业", "关联合同编号",
    "起租日", "到期日", "月租金", "单价", "计价方式", "免租期", "押金", "租约状态", "退租日期",
]

COMPANIES_3087 = [
    ("C001", "虚构星海科技有限公司", ROSTER_USCC["虚构星海科技有限公司"]),
    ("C002", "虚构远山文化传媒有限公司", ROSTER_USCC["虚构远山文化传媒有限公司"]),
    ("C003", "虚构青禾智能装备有限公司", ROSTER_USCC["虚构青禾智能装备有限公司"]),
    ("C004", "虚构北辰供应链管理有限公司", ROSTER_USCC["虚构北辰供应链管理有限公司"]),
    ("C005", "虚构听澜设计事务所有限公司", ROSTER_USCC["虚构听澜设计事务所有限公司"]),
]

CONTRACTS_3087 = [
    ("HT-2026-0001", "C001", "虚构星海科技有限公司"),
    ("HT-2026-0002", "C002", "虚构远山文化传媒有限公司"),
    ("HT-2026-0003", "C003", "虚构青禾智能装备有限公司"),
    ("HT-2026-0004", "C004", "虚构北辰供应链管理有限公司"),
    ("HT-2026-0005", "C005", "虚构听澜设计事务所有限公司"),
]

LEASE_ROWS: list[list[object]] = [
    ["3楼A5", "3", "独立办公室", "88㎡", "8", "虚构星海科技有限公司", "HT-2026-0001", "2026-01-01", "2026-12-31", "19600", "", "", "免租1个月", "39200", "在租", ""],
    ["3F-A06", "3", "独立办公室", "45.5", "5", "虚构星海科技有限公司", "HT-2026-0001", "2026-01-01", "2026-12-31", "", "1.8", "元/㎡/天", "", "24570", "在租", ""],
    ["三层A05", "3", "固定工位", "12 平方米", "1", "虚构远山文化传媒有限公司", "HT-2026-0002", "2026-02-01", "2027-01-31", "1200", "1200", "按工位每月", "", "2400", "在租", ""],
    ["3楼A7", "3", "固定工位", "12㎡", "1", "虚构远山文化传媒有限公司", "HT-2026-0002", "2026-02-01", "2027-01-31", "1200", "1200", "按工位每月", "免租2个月", "2400", "在租", ""],
    ["负一层B1", "-1", "仓储", "60平", "0", "虚构青禾智能装备有限公司", "HT-2026-0003", "2026-01-15", "2027-01-14", "1800", "", "", "", "3600", "在租", ""],
    ["B1层B2", "-1", "仓储", "30", "0", "虚构青禾智能装备有限公司", "HT-2026-0003", "2026-01-15", "2027-01-14", "900", "0.5", "元/㎡/天", "", "1800", "在租", ""],
    ["5楼B12", "5", "独立办公室", "120.5㎡", "12", "虚构北辰供应链管理有限公司", "HT-2026-0004", "2026-03-01", "2027-02-28", "", "2.2", "元/㎡/天", "免租3个月", "79530", "在租", ""],
    ["5楼B13", "5", "独立办公室", "120㎡", "12", "虚构北辰供应链管理有限公司", "HT-2026-0004", "2026-03-01", "2027-02-28", "8000", "2.2", "元/㎡/天", "", "79200", "在租", ""],
    ["8楼C3", "8", "会议室包月", "40", "0", "虚构听澜设计事务所有限公司", "HT-2026-0005", "2026-04-01", "2026-09-30", "6000", "", "", "", "6000", "预定", ""],
    ["2楼D1", "2", "流动工位", "9.9㎡", "1", "虚构星海科技有限公司", "HT-2026-0001", "2026-01-01", "2026-06-30", "", "900", "按工位每月", "", "1800", "已退租", "2026-05-31"],
    ["2楼D2", "2", "流动工位", "9.9㎡", "1", "虚构星海科技有限公司", "HT-2026-0001", "2026-01-01", "2026-06-30", "900", "", "", "", "1800", "已退租", ""],
    ["6楼E1", "6", "固定工位", "12", "1", "虚构远山文化传媒有限公司", "HT-2026-9999", "2026-05-01", "2027-04-30", "1200", "", "", "", "2400", "在租", ""],
    ["6楼E2", "6", "固定工位", "12", "1", "虚构星海科技有限公司", "HT-2026-0002", "2026-05-01", "2027-04-30", "1200", "", "", "", "2400", "在租", ""],
    ["7楼F1", "7", "独立办公室", "0", "4", "虚构青禾智能装备有限公司", "HT-2026-0003", "2026-06-01", "2027-05-31", "9000", "", "", "", "18000", "在租", ""],
    ["7楼F2", "7", "独立办公室", "5200", "20", "虚构青禾智能装备有限公司", "HT-2026-0003", "2026-06-01", "2027-05-31", "52000", "", "", "", "104000", "在租", ""],
    ["奇怪写法XYZ", "7", "仓储", "50", "0", "虚构听澜设计事务所有限公司", "HT-2026-0005", "2026-06-01", "2027-05-31", "1500", "", "", "", "3000", "在租", ""],
    ["9楼G1", "9", "独立办公室", "200.25㎡", "20", "虚构北辰供应链管理有限公司", "HT-2026-0004", "2026-07-01", "2027-06-30", "", "1.5", "元/㎡/天", "", "60075", "在租", ""],
    ["9楼G2", "9", "独立办公室", "200㎡", "20", "虚构北辰供应链管理有限公司", "HT-2026-0004", "2026-07-01", "2027-06-30", "91250", "1.5", "元/㎡/天", "", "60000", "在租", ""],
    ["10楼H1", "10", "固定工位", "15", "2", "虚构远山文化传媒有限公司", "HT-2026-0002", "2026-08-01", "2027-07-31", "2400", "1200", "按工位每月", "免租0.5个月", "", "在租", ""],
    ["10楼H2", "10", "固定工位", "15", "2", "虚构远山文化传媒有限公司", "HT-2026-0002", "2026-08-01", "2027-07-31", "2600", "1200", "按工位每月", "", "4800", "在租", ""],
    ["11楼J1", "11", "会议室包月", "80", "0", "虚构听澜设计事务所有限公司", "HT-2026-0005", "2026-09-01", "2027-08-31", "12000", "", "", "", "24000", "预定", ""],
    ["11楼J2", "11", "会议室包月", "80", "0", "虚构听澜设计事务所有限公司", "HT-2026-0005", "2026-09-01", "2027-08-31", "12000", "", "", "", "", "预定", ""],
    ["12楼K1", "12", "独立办公室", "45", "5", "虚构星海科技有限公司", "HT-2026-0001", "2026-10-01", "2027-09-30", "", "2", "元/㎡/天", "", "27375", "在租", ""],
    ["12楼K2", "12", "独立办公室", "45", "5", "虚构星海科技有限公司", "HT-2026-0001", "2026-10-01", "2027-09-30", "27375", "", "", "", "54750", "在租", ""],
    ["12楼K3", "12", "独立办公室", "60", "6", "虚构北辰供应链管理有限公司", "HT-2026-0004", "2026-10-01", "2027-09-30", "11000", "", "", "", "22000", "在租", ""],
    ["12楼K4", "12", "独立办公室", "60", "6", "虚构北辰供应链管理有限公司", "HT-2026-0004", "2026-10-01", "2027-09-30", "11000", "", "", "", "22000", "在租", ""],
    ["13楼L1", "13", "固定工位", "12㎡", "1", "虚构远山文化传媒有限公司", "HT-2026-0002", "2026-11-01", "2027-10-31", "900", "", "", "", "1800", "已退租", "2027-01-15"],
    ["13楼L2", "13", "固定工位", "12㎡", "1", "虚构远山文化传媒有限公司", "HT-2026-0002", "2026-11-01", "2027-10-31", "900", "", "", "", "1800", "已退租", ""],
    ["14楼M1", "14", "独立办公室", "33.33㎡", "3", "虚构青禾智能装备有限公司", "HT-2026-0003", "2026-01-01", "2026-12-31", "", "2.5", "元/㎡/天", "免租1个月", "25000", "在租", ""],
    ["14楼M2", "14", "独立办公室", "33.33㎡", "3", "虚构青禾智能装备有限公司", "HT-2026-0003", "2026-01-01", "2026-12-31", "25344", "", "", "", "25344", "在租", ""],
    ["15楼N1", "15", "仓储", "100平", "0", "虚构听澜设计事务所有限公司", "HT-2026-0005", "2026-02-01", "2027-01-31", "3000.5", "", "", "", "6001", "在租", ""],
    ["15楼N2", "15", "仓储", "100平", "0", "虚构听澜设计事务所有限公司", "HT-2026-0005", "2026-02-01", "2027-01-31", "3000.5", "", "", "", "6001", "在租", ""],
    ["16楼P1", "16", "独立办公室", "50㎡", "5", "虚构星海科技有限公司", "HT-2026-0001", "2026-03-01", "2026-08-31", "", "1.8", "元/㎡/天", "", "16425", "在租", ""],
    ["16楼P2", "16", "独立办公室", "50㎡", "5", "虚构星海科技有限公司", "HT-2026-0001", "2026-03-01", "2026-08-31", "27375", "1.8", "元/㎡/天", "", "27375", "在租", ""],
    ["17楼Q1", "17", "流动工位", "8", "1", "虚构北辰供应链管理有限公司", "HT-2026-0004", "2026-04-01", "2027-03-31", "800", "800", "按工位每月", "", "1600", "预定", ""],
    ["17楼Q2", "17", "流动工位", "8", "1", "虚构北辰供应链管理有限公司", "HT-2026-0004", "2026-04-01", "2027-03-31", "800", "800", "按工位每月", "", "1600", "预定", ""],
    ["18楼R1", "18", "独立办公室", "70㎡", "7", "虚构青禾智能装备有限公司", "HT-2026-0003", "2026-05-01", "2027-04-30", "14000", "", "", "免租2个月", "28000", "在租", ""],
    ["18楼R2", "18", "独立办公室", "70㎡", "7", "虚构青禾智能装备有限公司", "HT-2026-0003", "2026-05-01", "2027-04-30", "14000", "", "", "", "28000", "在租", ""],
    ["19楼S1", "19", "会议室包月", "25.5", "0", "虚构远山文化传媒有限公司", "HT-2026-0002", "2026-06-01", "2026-11-30", "5100", "", "", "", "10200", "在租", ""],
    ["19楼S2", "19", "会议室包月", "25.5", "0", "虚构远山文化传媒有限公司", "HT-2026-0002", "2026-06-01", "2026-11-30", "5100", "", "", "", "10200", "在租", ""],
]

# ---------------------------------------------------------------------------
# 2957 — reconciliation
# ---------------------------------------------------------------------------
RECON_COMPANY_HEADER = ["source_id", "site_id", "name", "uscc", "industry_code", "tier_code", "status"]
RECON_CONTACT_HEADER = ["source_id", "site_id", "name", "mobile", "title", "company_source_ids"]
RECON_RELATION_HEADER = ["source_id", "site_id", "contact_source_id", "company_source_id"]
RECON_TAG_HEADER = ["source_id", "site_id", "code", "name"]
RECON_TAG_RELATION_HEADER = ["source_id", "site_id", "tag_source_id", "company_source_id"]

TARGET_COMPANY_HEADER = ["id", "site_id", "name", "uscc", "industry_code", "tier_code", "status", "deleted_at"]
TARGET_CONTACT_HEADER = ["id", "site_id", "name", "mobile", "title", "company_source_ids", "deleted_at"]
TARGET_RELATION_HEADER = ["id", "site_id", "contact_source_id", "company_source_id", "deleted_at"]
TARGET_TAG_HEADER = ["id", "site_id", "code", "name", "deleted_at"]
TARGET_TAG_RELATION_HEADER = ["id", "site_id", "tag_source_id", "company_source_id", "deleted_at"]

SITE = "site-SH01"
SITE2 = "site-SZ02"


def build_recon_clean() -> dict[str, object]:
    """A completely clean dataset: 8 companies, 12 contacts, everything matches."""
    companies = [
        ("S-C01", SITE, "虚构星海科技有限公司", ROSTER_USCC["虚构星海科技有限公司"], "I65", "GOLD", "ACTIVE"),
        ("S-C02", SITE, "虚构远山文化传媒有限公司", ROSTER_USCC["虚构远山文化传媒有限公司"], "R90", "BASIC", "ACTIVE"),
        ("S-C03", SITE, "虚构青禾智能装备有限公司", ROSTER_USCC["虚构青禾智能装备有限公司"], "C34", "PLATINUM", "ACTIVE"),
        ("S-C04", SITE, "虚构北辰供应链管理有限公司", ROSTER_USCC["虚构北辰供应链管理有限公司"], "G54", "SILVER", "ACTIVE"),
        ("S-C05", SITE, "虚构听澜设计事务所有限公司", ROSTER_USCC["虚构听澜设计事务所有限公司"], "M74", "BRONZE", "SUSPENDED"),
        ("S-C06", SITE2, "虚构云杉教育咨询有限公司", "", "P82", "GOLD", "ACTIVE"),
        ("S-C07", SITE2, "虚构临川医疗器械有限公司", ROSTER_USCC["虚构云杉教育咨询有限公司"], "Q84", "BASIC", "EXPIRED"),
        ("S-C08", SITE2, "虚构沐阳新能源有限公司", ROSTER_USCC["虚构临川医疗器械有限公司"], "D44", "GOLD", "ACTIVE"),
    ]
    contacts = [
        ("S-P01", SITE, "李世杰", "13800000001", "CEO", "S-C01"),
        ("S-P02", SITE, "王敏", "13800000002", "制片人", "S-C02"),
        ("S-P03", SITE, "陈曦", "13800000003", "总监", "S-C03"),
        ("S-P04", SITE, "孙悦", "13800000004", "经理", "S-C03"),
        ("S-P05", SITE, "周航", "13800000005", "运营负责人", "S-C04"),
        ("S-P06", SITE, "吴桐", "13800000006", "主理人", "S-C05"),
        ("S-P07", SITE2, "郑楠", "13800000007", "校长助理", "S-C06"),
        ("S-P08", SITE2, "冯岚", "13800000008", "市场总监", "S-C07"),
        ("S-P09", SITE2, "许晴", "13800000009", "总经理", "S-C08"),
        ("S-P10", SITE, "何川", "13800000010", "店长", ""),
        ("S-P11", SITE2, "罗一鸣", "13800000011", "副总经理", "S-C08"),
        ("S-P12", SITE2, "邵洁", "13800000012", "调度经理", "S-C07"),
    ]
    relations = [
        ("S-R01", SITE, "S-P01", "S-C01"),
        ("S-R02", SITE, "S-P02", "S-C02"),
        ("S-R03", SITE, "S-P03", "S-C03"),
        ("S-R04", SITE, "S-P04", "S-C03"),
        ("S-R05", SITE, "S-P05", "S-C04"),
        ("S-R06", SITE, "S-P06", "S-C05"),
        ("S-R07", SITE2, "S-P07", "S-C06"),
        ("S-R08", SITE2, "S-P08", "S-C07"),
        ("S-R09", SITE2, "S-P09", "S-C08"),
        ("S-R10", SITE, "S-P10", "S-C04"),
        ("S-R11", SITE2, "S-P11", "S-C08"),
        ("S-R12", SITE2, "S-P12", "S-C07"),
    ]
    tags = [
        ("S-T01", SITE, "VIP", "重点会员"),
        ("S-T02", SITE, "NEW", "新入会"),
        ("S-T03", SITE2, "HIGH_RISK", "高风险"),
    ]
    tag_relations = [
        ("S-TR01", SITE, "S-T01", "S-C01"),
        ("S-TR02", SITE, "S-T02", "S-C02"),
        ("S-TR03", SITE2, "S-T03", "S-C07"),
    ]
    return {
        "companies": companies,
        "contacts": contacts,
        "relations": relations,
        "tags": tags,
        "tag_relations": tag_relations,
    }


def target_rows_from(clean: dict[str, list[tuple]], *, mapping: dict[str, str]) -> dict[str, list[list[object]]]:
    """Build the target side from the clean dataset through the migration map."""
    out: dict[str, list[list[object]]] = {}
    out["company"] = [
        [mapping[row[0]], row[1], row[2], row[3], row[4], row[5], row[6], ""] for row in clean["companies"]
    ]
    out["contact"] = [
        [mapping[row[0]], row[1], row[2], row[3], row[4], row[5], ""] for row in clean["contacts"]
    ]
    out["relation"] = [
        [mapping[row[0]], row[1], row[2], row[3], ""] for row in clean["relations"]
    ]
    out["tag"] = [[mapping[row[0]], row[1], row[2], row[3], ""] for row in clean["tags"]]
    out["tag_relation"] = [
        [mapping[row[0]], row[1], row[2], row[3], ""] for row in clean["tag_relations"]
    ]
    return out


#: Object types in report order; the index becomes the UUID's second group so the
#: same source id in different object types cannot collide.
_OBJECT_ORDER = ("company", "contact", "relation", "tag", "tag_relation")


def uuid_for(source_id: str, *, object_type: str = "company") -> str:
    """Deterministic, obviously-synthetic UUID for one (object type, source id)."""
    digits = "".join(ch for ch in source_id if ch.isdigit()) or "0"
    tail = int(digits) if digits else 0
    kind = _OBJECT_ORDER.index(object_type) if object_type in _OBJECT_ORDER else 99
    return f"00000000-0000-4000-{kind:02d}00-{tail:012d}"


def build_recon_defects() -> tuple[dict[str, list[list[object]]], list[str]]:
    """Plant exactly the six defect classes, each one *isolated* on its own object type.

    Design rules that keep the defect set diagnosable:

    * *缺失* and *多对一* are planted on **companies**.
    * *字段不一致* is planted on **contacts** (mobile + title).
    * *无关联企业* is planted on **contacts** (a contact with no company relation in
      either system).
    * *信用代码重复* is planted on **companies** (a second live company reuses one USCC).
    * *重复* is planted on **companies** (a fresh company maps to two target rows).

    Returns:
        ``(rows, planted)`` where ``rows`` holds ``target`` and ``mapping`` and
        ``planted`` is the human description list.
    """
    clean = build_recon_clean()
    # Two extra clean source rows used by the defect scenario.

    mapping = {
        row[0]: uuid_for(row[0], object_type=kind)
        for kind, rows in clean.items()
        for row in rows
    }
    target = target_rows_from(clean, mapping=mapping)

    # --- 缺失 (company): S-C06 loses its mapping and its target row.
    mapping.pop("S-C06")
    target["company"] = [row for row in target["company"] if row[0] != uuid_for("S-C06", object_type="company")]

    # --- 多对一 (company): S-C07 is redirected onto the S-C08 target row.
    mapping["S-C07"] = mapping["S-C08"]
    target["company"] = [row for row in target["company"] if row[0] != uuid_for("S-C07", object_type="company")]

    # --- 重复 (company): S-C06B is a *new* company mapped twice.
    clean["companies"].append(
        ["S-C06B", SITE, "虚构云杉教育咨询有限公司东区", "", "P82", "GOLD", "ACTIVE"]
    )
    dup_target = uuid_for("S-C06B", object_type="company")
    mapping["S-C06B"] = [dup_target, dup_target]
    for _ in range(2):
        target["company"].append(
            [dup_target, SITE, "虚构云杉教育咨询有限公司东区", "", "P82", "GOLD", "ACTIVE", ""]
        )

    # --- 字段不一致 (contact): mobile and title on two different contacts.
    for row in target["contact"]:
        if row[0] == uuid_for("S-P03", object_type="contact"):
            row[3] = "13800000099"
        if row[0] == uuid_for("S-P09", object_type="contact"):
            row[4] = "董事长"

    # --- 信用代码重复 (company): S-C09 is a second live company with S-C01's USCC.
    clean["companies"].append(
        ["S-C09", SITE, "虚构星海科技有限公司分店", clean["companies"][0][3], "I65", "GOLD", "ACTIVE"]
    )
    mapping["S-C09"] = uuid_for("S-C09", object_type="company")
    target["company"].append(
        [mapping["S-C09"], SITE, "虚构星海科技有限公司分店", clean["companies"][0][3], "I65", "GOLD", "ACTIVE", ""]
    )

    # --- 无关联企业 (contact): S-P13 has no company relation in either system.
    clean["contacts"].append(["S-P13", SITE, "柳絮", "13800000013", "顾问", ""])
    mapping["S-P13"] = uuid_for("S-P13", object_type="contact")
    target["contact"].append(
        [mapping["S-P13"], SITE, "柳絮", "13800000013", "顾问", "", ""]
    )

    # Control row: a soft-deleted target company with no source counterpart. It must
    # be excluded from effective counts and never reported as an orphan.
    target["company"].append(
        [uuid_for("S-C90", object_type="company"), SITE, "虚构已删除测试企业", "", "I65", "GOLD", "ACTIVE", "2025-02-01T10:00:00Z"]
    )

    planted = [
        "缺失：公司 S-C06 无迁移映射（公司目标行掉 1 条，行数差 1）",
        "多对一：公司 S-C07 映射到 S-C08 的目标记录（另产生 5 条公司字段差异）",
        "字段不一致：联系人 S-P03 手机号、S-P09 职务",
        "信用代码重复：S-C01 与 S-C09 共用同一统一社会信用代码且均未删除",
        "重复：公司 S-C06B 在迁移映射中出现两条 target_id",
        "无关联企业：联系人 S-P13 未关联任何企业（源与目标两侧都没有企业关系）",
    ]
    normalised = {
        sid: targets if isinstance(targets, list) else [targets]
        for sid, targets in mapping.items()
    }
    return {"target": target, "mapping": normalised}, planted


def main() -> int:
    """Write every fixture file; returns a process exit code."""
    # ---------------------------------------------------------------- 3076
    roster_dir = FIXTURES / "member_roster_3076"
    write_csv(roster_dir / "member_roster_sample.csv", ROSTER_HEADER, ROSTER_ROWS)

    def row_of(name: str) -> list[object]:
        for row in ROSTER_ROWS:
            if row[0] == name:
                return row
        raise KeyError(name)

    def roster_expectation(row_index: int, notes: list[str], codes: list[str], name: str = "") -> dict:
        row = ROSTER_ROWS[row_index]
        return {
            "row": row_index + 1,
            "company_name_raw": row[0],
            "company_name_expected": name or row[0],
            "notes": notes,
            "issues": codes,
        }

    roster_expected = {
        "ticket": "3076",
        "source_file": "member_roster_sample.csv",
        "row_count": len(ROSTER_ROWS),
        "import_date": "2025-01-15",
        "rows": [
            roster_expectation(0, ["第一条记录，字段齐全"], []),
            roster_expectation(1, ["到期日 2025-06-30 晚于导入日，状态保留「有效」"], []),
            roster_expectation(
                2,
                ["联系人与手机号均为 2 个，按顺序拆分：陈曦/13800000003，孙悦/13800000004"],
                [],
            ),
            roster_expectation(
                3,
                ["会员状态留空且到期日 2024-11-19 早于导入日 2025-01-15，推导为 expired 且 status_derived=true"],
                ["STATUS_DERIVED"],
            ),
            roster_expectation(
                4,
                ["客户经理「不存在的经理」不在员工目录，account_manager_user_id 置空"],
                ["STAFF_UNMATCHED"],
            ),
            roster_expectation(5, ["信用代码留空，自然键回退为企业名称"], []),
            roster_expectation(6, ["状态为「已过期」，保留源值"], []),
            roster_expectation(7, ["手机号带 +86 国家码，规范化为 13800000009"], []),
            roster_expectation(8, ["状态「流失」映射为 churned"], []),
            roster_expectation(9, ["状态「预定」不属于会员状态枚举，保持原值并告警"], ["VALUE_OUT_OF_RANGE"]),
            roster_expectation(
                10,
                ["会员状态留空且到期日 2024-12-31 早于导入日，推导为 expired"],
                ["STATUS_DERIVED"],
            ),
            roster_expectation(
                11,
                ["联系人以分隔符结尾：「马骁/」只有一个真实联系人、一个手机号，不触发拆分告警"],
                [],
            ),
            roster_expectation(12, ["企业人数留空，按空值保留"], []),
            roster_expectation(13, [], []),
            roster_expectation(14, [], []),
            roster_expectation(15, ["工位号留空"], []),
            roster_expectation(16, [], []),
            roster_expectation(
                17,
                ["联系人与手机号均为 2 个，按顺序拆分：严雪/13800000020，郑好/13800000021"],
                [],
            ),
            roster_expectation(18, ["入会日期与到期日期均留空，状态留空但无到期日可推导，按空值保留"], []),
            roster_expectation(19, [], []),
            roster_expectation(20, [], []),
            roster_expectation(21, [], []),
            roster_expectation(22, [], []),
            roster_expectation(
                23,
                ["信用代码与星海科技重复，但该行本身字段完整，重复由查重函数报告 DUPLICATE_KEY"],
                ["DUPLICATE_KEY"],
            ),
            roster_expectation(24, [], []),
            roster_expectation(25, [], []),
            roster_expectation(26, [], []),
            roster_expectation(27, [], []),
            roster_expectation(28, [], []),
            roster_expectation(29, [], []),
            roster_expectation(30, [], []),
            roster_expectation(31, [], []),
            roster_expectation(32, ["工位号留空"], []),
            roster_expectation(33, [], []),
            roster_expectation(34, [], []),
            roster_expectation(
                35,
                ["信用代码校验位不匹配，按无效代码处理，自然键回退为企业名称"],
                ["VALUE_OUT_OF_RANGE"],
            ),
        ],
    }
    write_json(roster_dir / "member_roster_expected.json", roster_expected)
    write_csv(
        roster_dir / "roster_criteria.csv",
        ["acceptance_criterion", "expectation"],
        [
            ["1", "README 对照表覆盖 18 个目标字段"],
            ["2", "第 3 行拆分出 2 个联系人与 2 个手机号且顺序对应"],
            ["3", "第 4 行与第 11 行状态推导为 expired 且 status_derived=true"],
            ["4", "第 5 行与第 13 行客户经理记 STAFF_UNMATCHED 且字段为空"],
            ["5", "36 行预演结果与 member_roster_expected.json 逐行一致"],
        ],
    )

    # ---------------------------------------------------------------- 3087
    lease_dir = FIXTURES / "lease_ledger_3087"
    write_csv(lease_dir / "lease_ledger_sample.csv", LEASE_HEADER, LEASE_ROWS)
    write_csv(
        lease_dir / "companies.csv",
        ["company_id", "name", "uscc"],
        [list(row) for row in COMPANIES_3087],
    )
    write_csv(
        lease_dir / "contracts.csv",
        ["contract_no", "company_id", "company_name", "batch_status"],
        [[no, cid, name, "committed"] for no, cid, name in CONTRACTS_3087],
    )

    def expected_code(raw: str) -> str:
        table = {
            "3楼A5": "F03-A005", "3F-A06": "F03-A006", "三层A05": "F03-A005", "3楼A7": "F03-A007",
            "负一层B1": "B01-B001", "B1层B2": "B01-B002", "5楼B12": "F05-B012", "5楼B13": "F05-B013",
            "8楼C3": "F08-C003", "2楼D1": "F02-D001", "2楼D2": "F02-D002", "6楼E1": "F06-E001",
            "6楼E2": "F06-E002", "7楼F1": "F07-F001", "7楼F2": "F07-F002", "9楼G1": "F09-G001",
            "9楼G2": "F09-G002", "10楼H1": "F10-H001", "10楼H2": "F10-H002", "11楼J1": "F11-J001",
            "11楼J2": "F11-J002", "12楼K1": "F12-K001", "12楼K2": "F12-K002", "12楼K3": "F12-K003",
            "12楼K4": "F12-K004", "13楼L1": "F13-L001", "13楼L2": "F13-L002", "14楼M1": "F14-M001",
            "14楼M2": "F14-M002", "15楼N1": "F15-N001", "15楼N2": "F15-N002", "16楼P1": "F16-P001",
            "16楼P2": "F16-P002", "17楼Q1": "F17-Q001", "17楼Q2": "F17-Q002", "18楼R1": "F18-R001",
            "18楼R2": "F18-R002", "19楼S1": "F19-S001", "19楼S2": "F19-S002",
        }
        return table.get(raw, "")

    def derived_rent(row: list[object]) -> tuple[str, str]:
        """Hand formula from the ticket; returns (monthly_cents_str, formula)."""
        if str(row[10]).strip() == "":
            return "", ""
        price = Decimal(str(row[10]))
        basis = str(row[11])
        if basis == "元/㎡/天":
            area = Decimal(str(row[3]).replace("㎡", "").replace("平方米", "").replace("平", "").strip())
            cents = (price * area * 365 / 12).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            return str(int(cents)), f"{price} × {area} × 365 ÷ 12"
        if basis == "按工位每月":
            desks = Decimal(str(row[4]))
            cents = (price * desks).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            return str(int(cents)), f"{price} × {desks}"
        return "", ""

    def area_x100(row: list[object]) -> str:
        raw = str(row[3])
        cleaned = raw.replace("㎡", "").replace("平方米", "").replace("平", "").strip()
        try:
            return str(int((Decimal(cleaned) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)))
        except Exception:  # noqa: BLE001 - zero/invalid areas are reported as empty
            return ""

    lease_expected = {
        "ticket": "3087",
        "source_file": "lease_ledger_sample.csv",
        "row_count": len(LEASE_ROWS),
        "prerequisite": {
            "committed_batch_present": True,
            "message_when_missing": "PREREQUISITE_MISSING",
        },
        "rows": [
            {
                "row": index + 1,
                "raw_unit_code": row[0],
                "unit_code": expected_code(str(row[0])),
                "area_sqm_x100": area_x100(row),
                "derived_monthly_rent_fen": derived_rent(row)[0],
                "rent_formula": derived_rent(row)[1],
                "intended_issues": [],
            }
            for index, row in enumerate(LEASE_ROWS)
        ],
    }
    issue_index: dict[int, tuple[list[str], str]] = {
        # 1-based row -> (issue codes, note)
        3: (["DUPLICATE_KEY"], "单元编号 三层A05 与第 1 行规范化后同为 F03-A005"),
        5: (["DATE_ORDER_INVALID"], "退租日期 2026-05-31 早于到期日但没有问题？—— 无：本行正常"),
        6: ([], ""),
        12: (["CONTRACT_UNMATCHED"], "合同编号 HT-2026-9999 不在合同台账"),
        13: (["LEASE_CONTRACT_COMPANY_MISMATCH"], "承租企业星海科技，合同 HT-2026-0002 的签约主体是远山文化"),
        14: (["AREA_OUT_OF_RANGE"], "面积为 0，超出 (0, 5000]"),
        15: (["AREA_OUT_OF_RANGE"], "面积 5200 平方米，超出 (0, 5000]"),
        16: (["UNIT_CODE_INVALID"], "「奇怪写法XYZ」无法规范化为标准单元编码"),
        8: (["RENT_INCONSISTENT"], "单价推算 79410 分与填报 8000 分相差过大"),
        18: (["RENT_INCONSISTENT"], "单价推算 91282 分与填报 91250 分相差 32 分，未超过 100 分阈值？—— 需要核对"),
        20: (["RENT_INCONSISTENT"], "单价推算 2400 分与填报 2600 分相差 200 分"),
        10: ([], ""),
        11: (["MOVED_OUT_DATE_MISSING"], "已退租但缺退租日期"),
        28: (["MOVED_OUT_DATE_MISSING"], "已退租但缺退租日期"),
    }
    lease_expected["rows"][4]["intended_issues"] = []
    for row_number, (codes, note) in issue_index.items():
        lease_expected["rows"][row_number - 1]["intended_issues"] = codes
        if note:
            lease_expected["rows"][row_number - 1]["intended_note"] = note
    # Correct the hand-estimated rows above that the generator cannot know precisely.
    lease_expected["rows"][17]["intended_issues"] = []
    lease_expected["rows"][17]["intended_note"] = "单价推算 91282 分与填报 91250 分相差 32 分 ≤ 100 分，不告警"
    write_json(lease_dir / "lease_ledger_expected.json", lease_expected)

    # ---------------------------------------------------------------- 2957
    recon_dir = FIXTURES / "recon_2957"
    clean = build_recon_clean()
    # clean dataset
    write_csv(recon_dir / "clean" / "source" / "companies.csv", RECON_COMPANY_HEADER, [list(r) for r in clean["companies"]])
    write_csv(recon_dir / "clean" / "source" / "contacts.csv", RECON_CONTACT_HEADER, [list(r) for r in clean["contacts"]])
    write_csv(recon_dir / "clean" / "source" / "relations.csv", RECON_RELATION_HEADER, [list(r) for r in clean["relations"]])
    write_csv(recon_dir / "clean" / "source" / "tags.csv", RECON_TAG_HEADER, [list(r) for r in clean["tags"]])
    write_csv(
        recon_dir / "clean" / "source" / "tag_relations.csv",
        RECON_TAG_RELATION_HEADER,
        [list(r) for r in clean["tag_relations"]],
    )
    clean_mapping = {
        row[0]: uuid_for(row[0], object_type=kind) for kind, rows in clean.items() for row in rows
    }
    write_csv(
        recon_dir / "clean" / "mapping.csv",
        ["source_id", "target_id"],
        [[k, v] for k, v in clean_mapping.items()],
    )
    clean_target = target_rows_from(clean, mapping=clean_mapping)
    write_csv(recon_dir / "clean" / "target" / "company.csv", TARGET_COMPANY_HEADER, clean_target["company"])
    write_csv(recon_dir / "clean" / "target" / "contact.csv", TARGET_CONTACT_HEADER, clean_target["contact"])
    write_csv(recon_dir / "clean" / "target" / "relation.csv", TARGET_RELATION_HEADER, clean_target["relation"])
    write_csv(recon_dir / "clean" / "target" / "tag.csv", TARGET_TAG_HEADER, clean_target["tag"])
    write_csv(
        recon_dir / "clean" / "target" / "tag_relation.csv",
        TARGET_TAG_RELATION_HEADER,
        clean_target["tag_relation"],
    )

    # defect dataset
    defects, planted_list = build_recon_defects()
    defects_source = build_recon_clean()
    defects_source["companies"].append(
        ["S-C09", SITE, "虚构星海科技有限公司分店", defects_source["companies"][0][3], "I65", "GOLD", "ACTIVE"]
    )
    defects_source["contacts"].append(["S-P13", SITE, "柳絮", "13800000013", "顾问", ""])
    defects_source["companies"].append(
        ["S-C06B", SITE, "虚构云杉教育咨询有限公司东区", "", "P82", "GOLD", "ACTIVE"]
    )
    write_csv(recon_dir / "defects" / "source" / "companies.csv", RECON_COMPANY_HEADER, defects_source["companies"])
    write_csv(recon_dir / "defects" / "source" / "contacts.csv", RECON_CONTACT_HEADER, defects_source["contacts"])
    write_csv(recon_dir / "defects" / "source" / "relations.csv", RECON_RELATION_HEADER, defects_source["relations"])
    write_csv(recon_dir / "defects" / "source" / "tags.csv", RECON_TAG_HEADER, defects_source["tags"])
    write_csv(
        recon_dir / "defects" / "source" / "tag_relations.csv",
        RECON_TAG_RELATION_HEADER,
        defects_source["tag_relations"],
    )
    mapping_defects = defects["mapping"]
    mapping_rows: list[list[object]] = []
    for source_id, targets in mapping_defects.items():
        for target_id in targets:
            mapping_rows.append([source_id, target_id])
    write_csv(recon_dir / "defects" / "mapping.csv", ["source_id", "target_id"], mapping_rows)
    headers = {
        "company": TARGET_COMPANY_HEADER,
        "contact": TARGET_CONTACT_HEADER,
        "relation": TARGET_RELATION_HEADER,
        "tag": TARGET_TAG_HEADER,
        "tag_relation": TARGET_TAG_RELATION_HEADER,
    }
    for object_type, header in headers.items():
        write_csv(
            recon_dir / "defects" / "target" / f"{object_type}.csv",
            header,
            defects["target"][object_type],
        )

    write_json(
        recon_dir / "expected_answers.json",
        {
            "ticket": "2957",
            "clean": {"expected_exit_code": 0, "expected_difference_count": 0},
            "defects": {
                "expected_exit_code": 1,
                "planted_defect_classes": planted_list,
                "must_detect_codes": [
                    "RECON_MISSING_IN_TARGET",
                    "RECON_DUPLICATE_TARGET",
                    "RECON_MANY_TO_ONE",
                    "RECON_FIELD_MISMATCH",
                    "RECON_COMPANY_UNLINKED",
                    "RECON_DUPLICATE_USCC",
                ],
                "must_not_contain_full_phone": True,
            },
            "sample": {"n": 3, "objects": ["company", "contact", "relation", "tag", "tag_relation"]},
        },
    )

    print("fixtures written under", FIXTURES)
    return 0


if __name__ == "__main__":
    sys.exit(main())
