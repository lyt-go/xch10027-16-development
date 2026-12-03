"""水质空缺的时间槽解析：把「2026-12-03 09:00」「2026-12-03 上午」等写法
归一到 (日期 YYYY-MM-DD, 时段) 二元组。

时段约定（采样班双时段轮班）：
- 上午：含「上午/早上/早晨/清晨」或小时 < 12
- 中午：含「中午/正午」或 12 点前后
- 下午：含「下午/午后」或 12 <= 小时 < 18
- 晚间：含「晚上/晚间/傍晚/夜间」或小时 >= 18
- 全天：只有日期、没有任何时段信息的记录（按整日记录处理，可覆盖任意时段检索）
"""
from __future__ import annotations

import re

SLOT_MORNING = "上午"
SLOT_NOON = "中午"
SLOT_AFTERNOON = "下午"
SLOT_EVENING = "晚间"
SLOT_ALL_DAY = "全天"

ROUTINE_SLOTS = [SLOT_MORNING, SLOT_AFTERNOON]
ALL_SLOTS = [SLOT_MORNING, SLOT_NOON, SLOT_AFTERNOON, SLOT_EVENING, SLOT_ALL_DAY]

_SLOT_KEYWORDS: list[tuple[str, str]] = [
    ("上午", SLOT_MORNING),
    ("早上", SLOT_MORNING),
    ("早晨", SLOT_MORNING),
    ("清晨", SLOT_MORNING),
    ("am", SLOT_MORNING),
    ("中午", SLOT_NOON),
    ("正午", SLOT_NOON),
    ("noon", SLOT_NOON),
    ("下午", SLOT_AFTERNOON),
    ("午后", SLOT_AFTERNOON),
    ("pm", SLOT_AFTERNOON),
    ("晚上", SLOT_EVENING),
    ("晚间", SLOT_EVENING),
    ("傍晚", SLOT_EVENING),
    ("夜间", SLOT_EVENING),
    ("夜", SLOT_EVENING),
    ("全天", SLOT_ALL_DAY),
    ("全日", SLOT_ALL_DAY),
]

# 各时段补采记录缺省时间戳（只给日期+时段时补齐一个可排序的时刻）
SLOT_DEFAULT_CLOCK = {
    SLOT_MORNING: "09:00",
    SLOT_NOON: "12:00",
    SLOT_AFTERNOON: "15:00",
    SLOT_EVENING: "19:00",
    SLOT_ALL_DAY: "00:00",
}

_DATE_RE = re.compile(r"(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})")
_CLOCK_RE = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")
_HOUR_RE = re.compile(r"(?<!\d)(\d{1,2})\s*(?:时|点|o'clock)", re.IGNORECASE)


def normalize_date(value: object) -> str | None:
    """抽取并归一化日期为 YYYY-MM-DD；无法识别返回 None。"""
    if value is None:
        return None
    match = _DATE_RE.search(str(value))
    if not match:
        return None
    year, month, day = (int(g) for g in match.groups())
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def normalize_slot(value: object) -> str | None:
    """把时段描述归一到标准时段；无法识别返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    lowered = text.casefold()
    for keyword, canonical in _SLOT_KEYWORDS:
        if keyword in lowered:
            return canonical
    clock = _CLOCK_RE.search(text)
    if clock:
        hour = int(clock.group(1))
        if hour < 12:
            return SLOT_MORNING
        if hour < 18:
            return SLOT_AFTERNOON
        return SLOT_EVENING
    hour_match = _HOUR_RE.search(text)
    if hour_match:
        hour = int(hour_match.group(1))
        if hour < 12:
            return SLOT_MORNING
        if hour < 18:
            return SLOT_AFTERNOON
        return SLOT_EVENING
    return None


def parse_time_point(value: object) -> tuple[str | None, str]:
    """返回 (date, slot)。

    有日期但无时段信息时 slot 为 ``全天``；连日期都没有时 date 为 None、slot 为 ``全天``。
    """
    date = normalize_date(value)
    slot = normalize_slot(value)
    if slot is None:
        slot = SLOT_ALL_DAY if date else SLOT_ALL_DAY
    return date, slot


def slot_rank(slot: str) -> int:
    return ALL_SLOTS.index(slot) if slot in ALL_SLOTS else 99


def default_timestamp(date: str | None, slot: str) -> str:
    """为补采记录生成落在目标时段内的监测时间字符串。"""
    clock = SLOT_DEFAULT_CLOCK.get(slot, "09:00")
    if date:
        return f"{date} {clock}"
    return clock


def slot_matches(record_slot: str | None, wanted_slot: str | None) -> bool:
    """记录时段是否覆盖检索时段。

    全天记录视为覆盖任意具体时段（整日监测值）；检索「全天」时只匹配全天/无时段记录。
    """
    if not wanted_slot or wanted_slot == SLOT_ALL_DAY:
        return (record_slot or SLOT_ALL_DAY) == SLOT_ALL_DAY
    if record_slot == SLOT_ALL_DAY:
        return True
    return record_slot == wanted_slot


# 水质字段 ↔ 监测项别名
ITEM_FIELD_MAP: dict[str, tuple[str, str]] = {
    "水温": ("水温读数", "℃"),
    "水温值": ("水温读数", "℃"),
    "水温读数": ("水温读数", "℃"),
    "温度": ("水温读数", "℃"),
    "气温": ("水温读数", "℃"),
    "water_temp": ("水温读数", "℃"),
    "temperature": ("水温读数", "℃"),
    "盐度": ("盐度读数", "psu"),
    "盐度读数": ("盐度读数", "psu"),
    "salinity": ("盐度读数", "psu"),
    "溶解氧": ("溶解氧", "mg/L"),
    "溶氧": ("溶解氧", "mg/L"),
    "do": ("溶解氧", "mg/L"),
    "ph": ("pH值", ""),
    "ph值": ("pH值", ""),
    "ph值": ("pH值", ""),
    "酸碱度": ("pH值", ""),
    "浊度": ("浊度", "NTU"),
    "turbidity": ("浊度", "NTU"),
}

# 工作单上展示的监测项中文名
FIELD_ITEM_LABEL = {
    "水温读数": "水温",
    "盐度读数": "盐度",
    "溶解氧": "溶解氧",
    "pH值": "pH",
    "浊度": "浊度",
}


def resolve_item(item: str | None) -> tuple[str, str, str]:
    """把监测项入参解析为 (item_label, field, unit)。默认水温。"""
    raw = str(item or "水温").strip()
    key = raw.casefold().replace(" ", "")
    if key in ITEM_FIELD_MAP:
        field, unit = ITEM_FIELD_MAP[key]
        return FIELD_ITEM_LABEL.get(field, raw), field, unit
    # 直接给了中文字段名
    if raw in FIELD_ITEM_LABEL:
        return FIELD_ITEM_LABEL[raw], raw, ""
    if raw in {"水温读数", "盐度读数", "溶解氧", "pH值", "浊度"}:
        return FIELD_ITEM_LABEL[raw], raw, ""
    return raw, "水温读数", "℃"


_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def extract_number(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _NUM_RE.search(str(value))
    return float(match.group()) if match else None


def normalize_reading(value: object, field: str) -> str:
    """把补采/迟报送来的读数归一到模块既有的展示写法（数值+单位）。"""
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    if field == "水温读数":
        number = extract_number(text)
        if number is None:
            return text
        if "℃" in text or "°C" in text or "°c" in text or "度" not in text and re.search(r"[A-Za-z]", text):
            # 已带单位（℃ / C 等），保留原始写法但统一为 ℃
            if "℃" not in text:
                return f"{number:g}℃"
            return text
        return f"{number:g}℃"
    if field == "盐度读数":
        number = extract_number(text)
        if number is not None and "psu" not in text.casefold():
            return f"{number:g}psu"
        return text
    if field == "溶解氧":
        number = extract_number(text)
        if number is not None and "mg" not in text.casefold():
            return f"{number:g}mg/L"
        return text
    if field == "浊度":
        number = extract_number(text)
        if number is not None and "ntu" not in text.casefold():
            return f"{number:g}NTU"
        return text
    return text
