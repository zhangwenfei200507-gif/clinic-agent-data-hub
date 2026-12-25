"""基于 ISO 3950:2016 标准生成精确的全量 FDI 牙位与口腔区域码字典（含 Universal/中文别名互检）。"""

from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = PROJECT_ROOT / "trusted_sources" / "dicts" / "fdi_tooth_codes.json"

CN_DIGIT = {
    1: "一",
    2: "二",
    3: "三",
    4: "四",
    5: "五",
    6: "六",
    7: "七",
    8: "八",
}

PERMANENT_TOOTH_NAMES = {
    1: ("中切牙", "Central Incisor", ["门牙", "大门牙", "中切", "一号牙"]),
    2: ("侧切牙", "Lateral Incisor", ["侧切", "边门牙", "二号牙"]),
    3: ("尖牙", "Canine", ["虎牙", "老虎牙", "犬齿", "三号牙"]),
    4: ("第一前磨牙", "First Premolar", ["第一双尖牙", "四号牙"]),
    5: ("第二前磨牙", "Second Premolar", ["第二双尖牙", "五号牙"]),
    6: ("第一磨牙", "First Molar", ["六龄齿", "第一大牙", "六号牙"]),
    7: ("第二磨牙", "Second Molar", ["第二大牙", "七号牙"]),
    8: ("第三磨牙", "Third Molar", ["智齿", "尽头牙", "立事牙", "八号牙"]),
}

DECIDUOUS_TOOTH_NAMES = {
    1: ("乳中切牙", "Deciduous Central Incisor", ["乳门牙"]),
    2: ("乳侧切牙", "Deciduous Lateral Incisor", []),
    3: ("乳尖牙", "Deciduous Canine", []),
    4: ("第一乳磨牙", "First Deciduous Molar", []),
    5: ("第二乳磨牙", "Second Deciduous Molar", []),
}

PERMANENT_QUADRANTS = {
    1: ("右上", "上右", "UR", "Maxillary Right", lambda n: 9 - n),      # 18->#1 ... 11->#8
    2: ("左上", "上左", "UL", "Maxillary Left", lambda n: 8 + n),       # 21->#9 ... 28->#16
    3: ("左下", "下左", "LL", "Mandibular Left", lambda n: 25 - n),     # 38->#17 ... 31->#24
    4: ("右下", "下右", "LR", "Mandibular Right", lambda n: 24 + n),    # 41->#25 ... 48->#32
}

DECIDUOUS_QUADRANTS = {
    5: ("右上", "上右", "UR", "Maxillary Right", ["E", "D", "C", "B", "A"]),  # 51->E ... 55->A
    6: ("左上", "上左", "UL", "Maxillary Left", ["F", "G", "H", "I", "J"]),   # 61->F ... 65->J
    7: ("左下", "下左", "LL", "Mandibular Left", ["O", "N", "M", "L", "K"]),  # 71->O ... 75->K
    8: ("右下", "下右", "LR", "Mandibular Right", ["P", "Q", "R", "S", "T"]), # 81->P ... 85->T
}

ORAL_AREAS = [
    ("00", "全口口腔区域", "Entire oral cavity", ["ALL", "全口", "上下颌全口", "满口"], "00"),
    ("01", "上颌区域", "Maxillary area", ["UPPER", "上颌", "上牙列", "上半口", "上排牙"], "01"),
    ("02", "下颌区域", "Mandibular area", ["LOWER", "下颌", "下牙列", "下半口", "下排牙"], "02"),
    ("03", "上颌右侧后牙区（六分区）", "Maxillary right sextant", ["右上后牙区", "右上大牙区"], "03"),
    ("04", "上颌前牙区（六分区）", "Maxillary anterior sextant", ["上前牙区", "上门牙区"], "04"),
    ("05", "上颌左侧后牙区（六分区）", "Maxillary left sextant", ["左上后牙区", "左上大牙区"], "05"),
    ("06", "下颌左侧后牙区（六分区）", "Mandibular left sextant", ["左下后牙区", "左下大牙区"], "06"),
    ("07", "下颌前牙区（六分区）", "Mandibular anterior sextant", ["下前牙区", "下门牙区"], "07"),
    ("08", "下颌右侧后牙区（六分区）", "Mandibular right sextant", ["右下后牙区", "右下大牙区"], "08"),
    ("10", "右上象限", "Upper right quadrant", ["Q1", "第一象限", "右上区"], "10"),
    ("20", "左上象限", "Upper left quadrant", ["Q2", "第二象限", "左上区"], "20"),
    ("30", "左下象限", "Lower left quadrant", ["Q3", "第三象限", "左下区"], "30"),
    ("40", "右下象限", "Lower right quadrant", ["Q4", "第四象限", "右下区"], "40"),
]


def build_fdi_dictionary() -> dict:
    entries: list[dict] = []
    seen_universal_perm: set[int] = set()
    seen_universal_decid: set[str] = set()

    # 1. 口腔区域与象限码 (ISO 3950:2016)
    for code, zh, en, aliases, iso_area in ORAL_AREAS:
        entries.append(
            {
                "code_value": code,
                "dentition": "AREA",
                "quadrant": code[0] if code.endswith("0") and code != "00" else "AREA",
                "display_name_zh": zh,
                "display_name_en": en,
                "universal_code": None,
                "palmer_code": None,
                "aliases": aliases,
                "iso_standard": f"ISO 3950:2016 ({iso_area})",
            }
        )

    # 2. 32 颗恒牙 (11-18, 21-28, 31-38, 41-48)
    for q, (q_zh, q_zh_alt, q_en_abbr, q_en, univ_fn) in PERMANENT_QUADRANTS.items():
        for n in range(1, 9):
            fdi = f"{q}{n}"
            univ_num = univ_fn(n)
            assert 1 <= univ_num <= 32, f"Universal 编号越界: {fdi} -> {univ_num}"
            assert univ_num not in seen_universal_perm, f"Universal 编号重复: {univ_num}"
            seen_universal_perm.add(univ_num)

            zh_name, en_name, extra_names = PERMANENT_TOOTH_NAMES[n]
            aliases = [
                f"{q_zh}{n}",
                f"{q_zh}{CN_DIGIT[n]}",
                f"{q_zh_alt}{n}",
                f"{q_zh_alt}{CN_DIGIT[n]}",
                f"{q_en_abbr}{n}",
                f"#{univ_num}",
                f"U{univ_num}",
                f"FDI-{fdi}",
                f"{q_zh}{zh_name}",
            ]
            # 补充临床极高频单字母口语（如 L6 常指左下6，但为了防歧义仅标明确象限简称）
            for extra in extra_names:
                aliases.append(f"{q_zh}{extra}")
                aliases.append(f"{q_zh_alt}{extra}")

            entries.append(
                {
                    "code_value": fdi,
                    "dentition": "PERMANENT",
                    "quadrant": f"Q{q}",
                    "display_name_zh": f"{q_zh}{zh_name}",
                    "display_name_en": f"{q_en} {en_name}",
                    "universal_code": str(univ_num),
                    "palmer_code": f"{q_en_abbr}{n}",
                    "aliases": list(dict.fromkeys(aliases)),
                    "iso_standard": "ISO 3950:2016",
                }
            )

    # 3. 20 颗乳牙 (51-55, 61-65, 71-75, 81-85)
    palmer_letters = {1: "A", 2: "B", 3: "C", 4: "D", 5: "E"}
    for q, (q_zh, q_zh_alt, q_en_abbr, q_en, univ_list) in DECIDUOUS_QUADRANTS.items():
        for n in range(1, 6):
            fdi = f"{q}{n}"
            univ_letter = univ_list[n - 1]
            assert univ_letter not in seen_universal_decid, f"乳牙 Universal 重复: {univ_letter}"
            seen_universal_decid.add(univ_letter)

            zh_name, en_name, extra_names = DECIDUOUS_TOOTH_NAMES[n]
            p_letter = palmer_letters[n]
            aliases = [
                f"{q_zh}乳{n}",
                f"{q_zh}{p_letter}",
                f"{q_zh_alt}乳{n}",
                f"{q_en_abbr}{p_letter}",
                f"#{univ_letter}",
                f"FDI-{fdi}",
                f"{q_zh}{zh_name}",
            ]
            for extra in extra_names:
                aliases.append(f"{q_zh}{extra}")

            entries.append(
                {
                    "code_value": fdi,
                    "dentition": "DECIDUOUS",
                    "quadrant": f"Q{q}",
                    "display_name_zh": f"{q_zh}{zh_name}",
                    "display_name_en": f"{q_en} {en_name}",
                    "universal_code": univ_letter,
                    "palmer_code": f"{q_en_abbr}{p_letter}",
                    "aliases": list(dict.fromkeys(aliases)),
                    "iso_standard": "ISO 3950:2016",
                }
            )

    # 严格互检：32 颗恒牙 + 20 颗乳牙 + 13 个区域码 = 65 条
    assert len(seen_universal_perm) == 32
    assert len(seen_universal_decid) == 20
    assert len(entries) == 65

    # 关键抽样黄金断言（防任何公式倒挂）
    by_code = {e["code_value"]: e for e in entries}
    assert by_code["18"]["universal_code"] == "1"
    assert by_code["11"]["universal_code"] == "8"
    assert by_code["21"]["universal_code"] == "9"
    assert by_code["26"]["universal_code"] == "14"
    assert by_code["28"]["universal_code"] == "16"
    assert by_code["38"]["universal_code"] == "17"
    assert by_code["36"]["universal_code"] == "19"
    assert by_code["31"]["universal_code"] == "24"
    assert by_code["41"]["universal_code"] == "25"
    assert by_code["46"]["universal_code"] == "30"
    assert by_code["48"]["universal_code"] == "32"
    assert by_code["55"]["universal_code"] == "A"
    assert by_code["85"]["universal_code"] == "T"

    return {
        "metadata": {
            "standard_name": "ISO 3950:2016 Dentistry — Designation system for teeth and areas of the oral cavity (FDI)",
            "version": "ISO-3950:2016",
            "effective_date": "2016-05-01",
            "publisher": "International Organization for Standardization (ISO) / FDI World Dental Federation",
            "reviewed_by": "qa_clinical_reviewer",
            "total_entries": len(entries),
            "breakdown": {
                "oral_areas_and_quadrants": 13,
                "permanent_teeth": 32,
                "deciduous_teeth": 20,
            },
        },
        "codes": entries,
    }


def main() -> None:
    data = build_fdi_dictionary()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已生成并互检通过 ISO 3950:2016 全量字典: {OUTPUT_PATH} (共 {data['metadata']['total_entries']} 条)")


if __name__ == "__main__":
    main()
