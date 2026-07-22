"""项目共享 schema 定义。

这里集中定义最终输出字段、字段单位和允许为空的字段。
其他模块应该引用这里的 TARGET_COLUMNS，避免不同文件里的列顺序不一致。
"""

from __future__ import annotations

TARGET_COLUMNS: list[str] = [
    "Paper",
    "Catalyst",
    "Loading / g",
    "Temperature / K",
    "Gas Mix",
    "Flow rate / mL min-1",
    "LHSV / h-1",
    "WHSV / h-1",
    "GHSV / h-1",
    "Pressure",
    "Conversion / %",
    "Selectivity / %",
]


COLUMN_UNITS: dict[str, str | None] = {
    "Paper": None,
    "Catalyst": None,
    "Loading / g": "g",
    "Temperature / K": "K",
    "Gas Mix": None,
    "Flow rate / mL min-1": "mL min-1",
    "LHSV / h-1": "h-1",
    "WHSV / h-1": "h-1",
    "GHSV / h-1": "h-1",
    "Pressure": None,
    "Conversion / %": "%",
    "Selectivity / %": "%",
}


NULLABLE_COLUMNS: set[str] = set(TARGET_COLUMNS)
