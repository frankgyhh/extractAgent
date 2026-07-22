"""文本字段抽取模块。

本模块使用规则和正则表达式从 PDF 文本或候选文本窗口中抽取字段证据。
SciBERT 只负责筛选候选窗口，真正的字段值仍由这里的规则抽取。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Callable, Iterable

from models import FieldEvidence
from schemas import TARGET_COLUMNS


Matcher = Callable[[str], Iterable[tuple[str, str]]]


REACTION_CONTEXT_KEYWORDS = {
    "reaction",
    "reactor",
    "pressure",
    "conversion",
    "selectivity",
    "yield",
    "feed",
    "fed",
    "flow",
    "space velocity",
    "ghsv",
    "whsv",
    "lhsv",
    "ethanol",
    "butanol",
    "guerbet",
    "catalytic",
}

CHARACTERISATION_CONTEXT_KEYWORDS = {
    "adsorption",
    "desorption",
    "physisorption",
    "bet",
    "surface area",
    "pore",
    "calcination",
    "calcined",
    "reduction",
    "reduced",
    "tpd",
    "xrd",
    "sem",
    "tem",
    "tga",
    "dta",
    "dsc",
    "dried",
    "annealed",
}

REACTION_SECTION_KEYWORDS = {
    "catalytic test",
    "catalytic tests",
    "catalyst testing",
    "catalytic reaction",
    "catalytic reactions",
    "reaction condition",
    "reaction conditions",
    "reaction was started",
    "reactionwasstarted",
    "reactiontemperature",
    "catalytic activity",
    "performance",
    "ethanol coupling",
    "conversion of ethanol",
    "ethanol conversion",
    "butanol selectivity",
    "fixed-bed",
    "reactor",
    "pressure",
    "feed",
    "flow",
    "space velocity",
}

NON_REACTION_SECTION_KEYWORDS = {
    "catalyst preparation",
    "preparation of catalysts",
    "characterization",
    "characterisation",
    "xrd",
    "tpd",
    "tpr",
    "bet",
    "sem",
    "tem",
    "calcination",
    "calcined",
    "reduction",
    "reduced",
    "physisorption",
    "thermogravimetric",
    "introduction",
    "literature review",
}


def clean_text(text: str) -> str:
    """清洗文本中的 PDF 抽取噪声。

    参数:
        text: 原始文本。

    返回:
        替换特殊连字符、压缩空白后的文本。
    """
    text = text.replace("\u2212", "-")
    text = text.replace("\u2013", "-")
    text = text.replace("\u2014", "-")
    text = text.replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def local_context(text: str, match: re.Match[str], width: int = 90) -> str:
    """获取正则命中位置附近的局部上下文。

    参数:
        text: 完整文本。
        match: 正则匹配对象。
        width: 命中位置左右各保留的字符数。

    返回:
        小写形式的局部上下文字符串。
    """
    start = max(0, match.start() - width)
    end = min(len(text), match.end() + width)
    return text[start:end].lower()


def has_reaction_context(context: str) -> bool:
    """判断局部上下文是否像反应条件或性能描述。

    参数:
        context: 局部上下文文本。

    返回:
        如果包含 reaction、conversion、GHSV 等关键词则为 True。
    """
    return any(keyword in context for keyword in REACTION_CONTEXT_KEYWORDS)


def has_characterisation_context(context: str) -> bool:
    """判断局部上下文是否像材料表征描述。

    参数:
        context: 局部上下文文本。

    返回:
        如果包含 BET、XRD、TPD、calcination 等表征关键词则为 True。
    """
    return any(keyword in context for keyword in CHARACTERISATION_CONTEXT_KEYWORDS)


def has_allowed_reaction_condition_context(context: str) -> bool:
    """Return True only when a condition value appears in a reaction/test context."""
    lowered = context.lower()
    if re.search(r"\bfig(?:ure)?\.?\s*\d", lowered):
        return False
    has_reaction_hint = any(keyword in lowered for keyword in REACTION_SECTION_KEYWORDS)
    has_blocked_hint = any(keyword in lowered for keyword in NON_REACTION_SECTION_KEYWORDS)
    if has_blocked_hint and not has_reaction_hint:
        return False
    return has_reaction_hint


def is_catalyst_treatment_flow_context(context: str) -> bool:
    """Return True when a gas flow belongs to catalyst preparation or pretreatment.

    A nearby word such as ``reaction`` is not enough to accept a flow value.  For
    example, papers commonly write "prior to batch reactions, the catalyst was
    reduced under a hydrogen flow".  That is a treatment condition, rather than
    the reactor feed flow required by the final schema.
    """
    treatment_markers = (
        "prior to batch reaction",
        "prior to reaction",
        "pretreat",
        "pre-treat",
        "treated under",
        "catalyst was treated",
        "catalyst treatment",
        "catalyst preparation",
        "prepared by",
        "calcined",
        "calcination",
        "reduced at",
        "reduced under",
        "reduced in situ",
        "reduction",
        "activation",
        "temperature-programmed reduction",
        "temperature programmed reduction",
        "tpr",
        "characterization",
        "characterisation",
        "thermal conductivity detector",
    )
    lowered = context.lower()
    if any(marker in lowered for marker in treatment_markers):
        return True

    # 双栏 PDF 可能把 "prior to catalytic tests" 和氢气还原句交错排列，
    # 导致流量附近缺少完整的 reduced 关键词，因此额外识别该组合。
    return bool(re.search(r"prior\s+to.{0,50}\b(?:hydrogen|h2)\b", lowered))


def is_reaction_feed_flow_context(context: str) -> bool:
    """判断流量附近是否明确描述反应器进料或载气。"""
    feed_markers = (
        "was introduced",
        "were introduced",
        "continuously fed",
        "feed flow",
        "feeding flow",
        "carrier gas",
        "inert gas carrier",
    )
    return any(marker in context.lower() for marker in feed_markers)


def is_tpr_probe_flow_context(context: str, candidate_text: str) -> bool:
    """识别 TPR 表征使用的探针气流量，避免当作催化反应流量。"""
    lowered_text = candidate_text.lower()
    has_tpr = "tpr" in lowered_text or "temperature-programmed reduction" in lowered_text
    if not has_tpr:
        return False
    return bool(
        re.search(
            r"flow\s*rate\s*of.{0,60}vol\s*%",
            context,
            flags=re.IGNORECASE,
        )
    )


def is_liquid_reactant_flow(text: str, match: re.Match[str]) -> bool:
    """识别液体反应物泵速；目标 Flow rate 字段只保存气体流量。"""
    prefix = text[max(0, match.start() - 55):match.start()].lower()
    liquid_names = r"(?:ethanol|methanol|butanol|propanol|acetone|liquid|solution)"
    return bool(
        re.search(rf"{liquid_names}\s*\([^)]*$", prefix)
        or re.search(rf"{liquid_names}.{{0,25}}(?:fed|feed|pumped)\s*(?:at|of)?\s*$", prefix)
    )


def kelvin_numbers(raw: str) -> list[float]:
    """从温度字符串中读取数字。

    参数:
        raw: 原始温度字符串。

    返回:
        提取出的数字列表。
    """
    return [float(number) for number in re.findall(r"\d+(?:\.\d+)?", raw)]


def celsius_to_kelvin_text(raw: str) -> str:
    """把摄氏度数值或范围转换成 Kelvin 字符串。

    参数:
        raw: 包含摄氏度的原始字符串。

    返回:
        Kelvin 数值字符串；范围会输出为 ``min-max``。
    """
    numbers = [float(number) for number in re.findall(r"\d+(?:\.\d+)?", raw)]
    kelvin = [round(number + 273.15) for number in numbers]
    if len(kelvin) >= 2:
        return f"{min(kelvin)}-{max(kelvin)}"
    if len(kelvin) == 1:
        return str(kelvin[0])
    return raw


def extract_temperature(text: str) -> Iterable[tuple[str, str]]:
    """抽取反应温度。

    参数:
        text: 候选文本或页面文本。

    返回:
        ``(value, evidence)`` 迭代器。value 是标准化温度，evidence 是原始命中文本。
    """
    patterns = [
        r"(?:reaction\s+temperature|reaction\s+temperatures|temperature(?: range)?|temperatures?)\s+(?:of\s+|was\s+|were\s+|at\s+)?(\d+(?:\.\d+)?\s*-\s*\d+(?:\.\d+)?\s*(?:°|｡)?\s*[Cc])",
        r"(?:reaction\s+temperature|reaction\s+temperatures|temperature(?: range)?|temperatures?)\s+(?:of\s+|was\s+|were\s+|at\s+)?(\d+(?:\.\d+)?\s*(?:°|｡)?\s*[Cc])",
        r"(?:reaction\s+temperature|reaction\s+temperatures|temperature(?: range)?|temperatures?)\s+(?:of\s+|was\s+|were\s+|at\s+)?(\d+(?:\.\d+)?\s*-\s*\d+(?:\.\d+)?\s*K)",
        r"(?:reaction\s+temperature|reaction\s+temperatures|temperature(?: range)?|temperatures?)\s+(?:of\s+|was\s+|were\s+|at\s+)?(\d+(?:\.\d+)?\s*K)",
        r"(?:react(?:ion|or|ed)?|carried out|performed|tested|operated)\s+(?:[^.]{0,60}?\s+)?at\s+(\d+(?:\.\d+)?\s*(?:°|｡)?\s*[Cc])",
        r"(?:react(?:ion|or|ed)?|carried out|performed|tested|operated)\s+(?:[^.]{0,60}?\s+)?at\s+(\d+(?:\.\d+)?\s*K)",
        r"(?:isothermal\s+zone\s+of|isothermal\s+zone\s+at|maintained\s+at)\s+(\d+(?:\.\d+)?\s*K)",
        r"pressure\s+and\s+(\d+(?:\.\d+)?\s*K)",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            raw = match.group(1)
            context = local_context(text, match, width=220)
            if not has_allowed_reaction_condition_context(context):
                continue
            if "K" in raw.upper() and all(number < 400 for number in kelvin_numbers(raw)):
                continue
            value = celsius_to_kelvin_text(raw) if "C" in raw.upper() else raw.replace(" ", "")
            yield value, match.group(0)


def extract_loading(text: str) -> Iterable[tuple[str, str]]:
    """抽取 catalyst loading / catalyst mass。

    参数:
        text: 候选文本或页面文本。

    返回:
        ``(value, evidence)`` 迭代器，value 通常是 g 单位前的数值或范围。
    """
    compact_text = re.sub(r"\s+", "", text)
    for match in re.finditer(
        r"(\d+(?:\.\d+)?)gofthecatalyst(?:was|is)?loaded",
        compact_text,
        flags=re.IGNORECASE,
    ):
        if has_allowed_reaction_condition_context(text):
            yield match.group(1), match.group(0)

    patterns = [
        r"(\d+(?:\.\d+)?\s*-\s*\d+(?:\.\d+)?\s*g\s*(?:of\s+(?:the\s+)?)?catalysts?)",
        r"(\d+(?:\.\d+)?\s*g\s*(?:of\s+(?:the\s+)?)?catalysts?)",
        r"(catalyst charge\s+of\s+\d+(?:\.\d+)?\s*g)",
        r"(?:(?:amount|mass|weight)\s+of\s+(?:the\s+)?)?catalyst\s*(?:amount|mass|charge)?\s*(?:was|were|is|:|=|of)\s*(\d+(?:\.\d+)?\s*g)",
        r"(?:amount|mass|weight)\s+of\s+(?:the\s+)?catalyst(?:\s+used)?\s*(?:was|were|is|:|=|of)\s*(\d+(?:\.\d+)?\s*g)",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            context = local_context(text, match, width=220)
            if not has_allowed_reaction_condition_context(context):
                continue
            raw = match.group(1)
            number_part = re.search(r"\d+(?:\.\d+)?(?:\s*-\s*\d+(?:\.\d+)?)?", raw)
            yield number_part.group(0).replace(" ", "") if number_part else raw, match.group(0)


def extract_gas_mix(text: str) -> Iterable[tuple[str, str]]:
    """抽取反应气氛或 feed composition。

    参数:
        text: 候选文本或页面文本。

    返回:
        ``(value, evidence)`` 迭代器，例如 ``3% ethanol/N2``。
    """
    compact_text = re.sub(r"\s+", "", text)
    for match in re.finditer(r"(\d+(?:\.\d+)?)gh-1ofethanolinaflowofn(?:2)?", compact_text, flags=re.IGNORECASE):
        if not has_allowed_reaction_condition_context(text):
            continue
        value = f"{match.group(1)} g h-1 ethanol in N2"
        yield value, match.group(0)

    for match in re.finditer(
        r"ethanol.{0,500}?withn2asthecarriergas",
        compact_text,
        flags=re.IGNORECASE,
    ):
        if has_allowed_reaction_condition_context(text):
            yield "ethanol/N2", match.group(0)

    detailed_feed_found = False
    detailed_feed_pattern = (
        r"(feed\s*,?\s*\d+(?:\.\d+)?\s*(?:kPa|bar|MPa)\s*"
        r"(?:ethanol|methanol|butanol|alcohol)(?::(?:ethanol|acetone|butanol|alcohol))+\s*"
        r"mixture\s*\([^)]*\)\s*,?\s*balance\s+[A-Za-z0-9]+)"
    )
    for match in re.finditer(detailed_feed_pattern, text, flags=re.IGNORECASE):
        context = local_context(text, match, width=180)
        if not has_allowed_reaction_condition_context(context):
            continue
        value = re.sub(r"^feed\s*,?\s*", "", match.group(1), flags=re.IGNORECASE)
        yield value, match.group(0)
        detailed_feed_found = True

    patterns = [
        r"(\d+(?:\.\d+)?\s*(?:vol\.\s*)?%\s*(?:ethanol|methanol|butanol|alcohol)\s*/\s*[A-Za-z0-9]+)",
        r"(\d+(?:\.\d+)?\s*(?:vol\.\s*)?%\s+(?:ethanol|methanol|butanol|alcohol)\s+in\s+[A-Za-z0-9]+)",
        r"(\d+(?:\.\d+)?\s*g\s*h\s*-?1\s+(?:of\s+)?(?:ethanol|methanol|butanol|alcohol))",
        r"(\d+(?:\.\d+)?\s*bar\s+(?:of\s+)?(?:ethanol|methanol|butanol|alcohol))",
        r"((?:ethanol|methanol|butanol|alcohol)[\s\S]{0,180}?\bwith\s+(?:N\s*2|nitrogen|Ar|argon)\s+as\s+(?:the\s+)?carrier\s+gas)",
        r"((?:ethanol|methanol|butanol|alcohol)\s*/\s*N\s*2)",
        r"((?:ethanol|methanol|butanol|alcohol)\s*/\s*Ar)",
        r"((?:ethanol|methanol|butanol|alcohol)\s+(?:in|with)\s+(?:N2|nitrogen|Ar|argon))",
        r"((?:ethanol|methanol|butanol|alcohol)\s+(?:was\s+)?co-fed\s+with\s+(?:[^.]{0,30}\s+)?(?:N2|nitrogen|Ar|argon))",
    ]
    for pattern_index, pattern in enumerate(patterns):
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            if detailed_feed_found and pattern_index == 3:
                continue
            context = local_context(text, match)
            if not has_allowed_reaction_condition_context(context):
                continue
            value = match.group(1).strip()
            if re.search(r"\bwater\b|aqueous", value, flags=re.IGNORECASE):
                continue
            carrier_match = re.search(
                r"\b(N\s*2|nitrogen|Ar|argon)\s+as\s+(?:the\s+)?carrier\s+gas\b",
                value,
                flags=re.IGNORECASE,
            )
            if carrier_match:
                carrier = re.sub(r"\s+", "", carrier_match.group(1).lower())
                value = "ethanol/N2" if carrier in {"n2", "nitrogen"} else "ethanol/Ar"
            value = re.sub(r"\s+(?:in|with)\s+nitrogen\b", "/N2", value, flags=re.IGNORECASE)
            value = re.sub(r"\s+(?:in|with)\s+N2\b", "/N2", value, flags=re.IGNORECASE)
            value = re.sub(r"\s+(?:in|with)\s+argon\b", "/Ar", value, flags=re.IGNORECASE)
            value = re.sub(r"\s+(?:in|with)\s+Ar\b", "/Ar", value, flags=re.IGNORECASE)
            value = re.sub(r"\s+(?:was\s+)?co-fed\s+with\s+(?:[^.]{0,30}\s+)?(?:N2|nitrogen)\b", "/N2", value, flags=re.IGNORECASE)
            value = re.sub(r"\s+(?:was\s+)?co-fed\s+with\s+(?:[^.]{0,30}\s+)?(?:Ar|argon)\b", "/Ar", value, flags=re.IGNORECASE)
            value = re.sub(r"/\s*N$", "/N2", value, flags=re.IGNORECASE)
            yield value, match.group(0)


def extract_flow_rate(text: str) -> Iterable[tuple[str, str]]:
    """抽取流速字段。

    参数:
        text: 候选文本或页面文本。

    返回:
        ``(value, evidence)`` 迭代器，例如 ``50 mL min-1``。
    """
    # 科学论文存在多种等价单位写法，例如标准状态体积常写成 ``mLSTP/min``。
    flow_unit = r"(?:mL\s*(?:[_\s]?STP)?\s*(?:/\s*min|\s*min\s*-\s*1)|sccm)"
    patterns = [
        rf"(\d+(?:\.\d+)?\s*{flow_unit})",
        rf"(flow rate\s+of\s+\d+(?:\.\d+)?\s*{flow_unit})",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            context = local_context(text, match)
            is_feed_flow = is_reaction_feed_flow_context(context)
            if is_liquid_reactant_flow(text, match):
                continue
            if is_tpr_probe_flow_context(context, text):
                continue
            if is_catalyst_treatment_flow_context(context) and not is_feed_flow:
                continue
            if not is_feed_flow and not has_allowed_reaction_condition_context(context):
                continue
            yield match.group(1), match.group(0)


def extract_space_velocity(label: str) -> Matcher:
    """生成 LHSV / WHSV / GHSV 抽取函数。

    参数:
        label: 空速字段名，例如 ``LHSV``、``WHSV`` 或 ``GHSV``。

    返回:
        一个 matcher 函数；该函数接收文本并返回 ``(value, evidence)``。
    """
    def _extract(text: str) -> Iterable[tuple[str, str]]:
        """抽取指定类型的 space velocity。"""
        patterns = [
            rf"({label}\s*(?:=|of|ranging between about)?\s*\d+(?:\.\d+)?\s*(?:-|and|to)?\s*\d*(?:\.\d+)?\s*h\s*-1)",
            rf"({label}\s*=\s*\d+(?:\.\d+)?)",
            rf"({label.lower().replace('hsv', ' hourly space velocity')}\s*(?:of|=)?\s*\d+(?:\.\d+)?\s*(?:-|and|to)?\s*\d*(?:\.\d+)?\s*h\s*-1)",
        ]
        for pattern in patterns:
            for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                context = local_context(text, match)
                if not has_allowed_reaction_condition_context(context):
                    continue
                raw = match.group(1)
                raw_without_unit_power = re.sub(r"h\s*-1", "h", raw, flags=re.IGNORECASE)
                nums = re.findall(r"\d+(?:\.\d+)?", raw_without_unit_power)
                if len(nums) >= 2:
                    values = sorted(float(num) for num in nums[-2:])
                    value = f"{values[0]:g}-{values[1]:g}"
                elif len(nums) == 1:
                    value = nums[0]
                else:
                    value = raw
                yield value, match.group(0)

    return _extract


def extract_pressure(text: str) -> Iterable[tuple[str, str]]:
    """抽取反应压力。

    参数:
        text: 候选文本或页面文本。

    返回:
        ``(value, evidence)`` 迭代器；atmospheric pressure 会转成 ``101 kPa``。
    """
    patterns = [
        r"(\d+(?:\.\d+)?\s*(?:kPa|MPa|bar|atm|psig))",
        r"(\d+(?:\.\d+)?\s*(?:kPa|MPa|bar|atm|psig))\s+pressure",
        r"(nearly atmospheric pressure|atmospheric pressure)",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            raw = match.group(1)
            context = local_context(text, match)
            trailing_text = text[match.end() : match.end() + 70].lower()
            if (
                re.match(r"\s*(?:ethanol|acetone|butanol|alcohol)", trailing_text)
                and any(keyword in context for keyword in {"feed", "mixture", "balance"})
            ):
                continue
            if "atmospheric" not in raw.lower():
                if not has_allowed_reaction_condition_context(context):
                    continue
                pressure_near_context = local_context(text, match, width=45)
                pressure_number = re.search(r"\d+(?:\.\d+)?", raw)
                if re.search(r"pelletized|pelletised|mesh|sieves|calcination", pressure_near_context):
                    continue
                if "psig" in raw.lower() and pressure_number and float(pressure_number.group(0)) > 1000:
                    continue
                if re.search(r"hydrogen|activation|reduction|reduced", context):
                    continue
            elif not has_allowed_reaction_condition_context(context):
                continue
            if "atmospheric" in raw.lower():
                value = "101 kPa"
            elif "psig" in raw.lower():
                number = float(re.search(r"\d+(?:\.\d+)?", raw).group(0))
                value = f"{number * 0.00689476:.2f} MPa"
            else:
                value = raw
            yield value, match.group(0)


def extract_conversion(text: str) -> Iterable[tuple[str, str]]:
    """抽取 conversion 百分比。

    参数:
        text: 候选文本或页面文本。

    返回:
        ``(value, evidence)`` 迭代器，value 通常只保留百分数数值。
    """
    patterns = [
        r"(\d+(?:\.\d+)?\s*%\s+(?:ethanol\s+)?conversion)",
        r"((?:ethanol\s+)?conversion\s+(?:of|was|reached|=)?\s*\d+(?:\.\d+)?\s*%)",
        r"(X\s*[A-Za-z0-9]*\s*=\s*\d+(?:\.\d+)?\s*%)",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            raw = match.group(1)
            number = re.search(r"\d+(?:\.\d+)?", raw)
            yield number.group(0) if number else raw, match.group(0)


def extract_selectivity(text: str) -> Iterable[tuple[str, str]]:
    """抽取 selectivity 百分比。

    参数:
        text: 候选文本或页面文本。

    返回:
        ``(value, evidence)`` 迭代器，value 通常只保留百分数数值。
    """
    patterns = [
        r"(\d+(?:\.\d+)?\s*%\s+(?:[A-Za-z0-9\-]+\s+)?selectivity)",
        r"((?:[A-Za-z0-9\-]+\s+)?selectivity\s+(?:of|was|reached|=|to)?\s*\d+(?:\.\d+)?\s*%)",
        r"(S\s*[A-Za-z0-9]*\s*=\s*\d+(?:\.\d+)?\s*%)",
    ]
    non_target_products = {
        "ethyl acetate",
        "acetaldehyde",
        "diethyl ether",
        "ether",
        "ethyl butyrate",
        "hexanol",
        "ethylene",
    }
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            raw = match.group(1)
            context = local_context(text, match, width=90)
            if "butanol" not in raw.lower() and any(product in context for product in non_target_products):
                continue
            number = re.search(r"\d+(?:\.\d+)?", raw)
            yield number.group(0) if number else raw, match.group(0)


def extract_catalyst(text: str) -> Iterable[tuple[str, str]]:
    """抽取 catalyst 名称或组成。

    参数:
        text: 候选文本或页面文本。

    返回:
        ``(value, evidence)`` 迭代器，例如 ``Cu-Mg-Al`` 或 ``10% MgO/C``。

    说明:
        该规则比较保守，但仍可能误抽仪器名或表征缩写，后处理会继续过滤。
    """
    formula = r"(?:[A-Z][a-z]?\d*){1,4}"
    support_or_formula = rf"(?:{formula}|AC|HAP|FAP|TCP|Al2O3|SiO2|ZrO2|CeO2)"
    patterns = [
        rf"(\d+(?:\.\d+)?\s*(?:wt\.\s*)?%\s*{support_or_formula}(?:/{support_or_formula})?)",
        rf"({support_or_formula}(?:-{support_or_formula}){{1,3}})",
        rf"({support_or_formula}/{support_or_formula})",
    ]
    blacklist = {
        "SEM/EDX",
        "TGA-DTA",
        "TGA-DTA-DSC",
        "ZB-WAX",
        "ZB-WAXpluscolumn",
        "Autosorb",
        "CNR",
    }
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            raw = match.group(1).strip()
            raw = clean_catalyst_candidate(raw)
            if raw.lower().startswith(("fig", "table", "scheme")):
                continue
            if any(blocked.lower() in raw.lower() for blocked in blacklist):
                continue
            if len(raw) > 40:
                continue
            if raw in {"C-C", "C-Cc", "N-N"}:
                continue
            yield raw, match.group(0)


def clean_catalyst_candidate(raw: str) -> str:
    """清洗 catalyst 候选字符串。

    参数:
        raw: 原始 catalyst 字符串。

    返回:
        去掉部分 PDF 粘连造成的尾部噪声后的 catalyst 字符串。
    """
    raw = raw.strip()
    if len(raw) >= 3 and raw[-1].islower() and raw[-1] in {"a", "c", "d", "p", "r", "s", "w"} and raw[-2].isupper():
        raw = raw[:-1]
    return raw


FIELD_MATCHERS: dict[str, Matcher] = {
    "Paper": lambda text: [],
    "Catalyst": extract_catalyst,
    "Loading / g": extract_loading,
    "Temperature / K": extract_temperature,
    "Gas Mix": extract_gas_mix,
    "Flow rate / mL min-1": extract_flow_rate,
    "LHSV / h-1": extract_space_velocity("LHSV"),
    "WHSV / h-1": extract_space_velocity("WHSV"),
    "GHSV / h-1": extract_space_velocity("GHSV"),
    "Pressure": extract_pressure,
    "Conversion / %": extract_conversion,
    "Selectivity / %": extract_selectivity,
}


def unique_match_values(match_list: list[tuple[str, str]]) -> set[str]:
    """Return normalized unique values from matcher output."""
    return {clean_text(value).lower() for value, _ in match_list if clean_text(value)}


def is_ambiguous_performance_window(field_matches: dict[str, list[tuple[str, str]]]) -> bool:
    """Detect text windows where catalyst-performance linking is unsafe.

    A prose window that mentions several catalysts and one or more performance
    values is usually a comparison sentence, not one row of experimental data.
    Such windows are still useful for context, but they should not directly
    create catalyst/performance records.
    """
    catalyst_count = len(unique_match_values(field_matches.get("Catalyst", [])))
    conversion_count = len(unique_match_values(field_matches.get("Conversion / %", [])))
    selectivity_count = len(unique_match_values(field_matches.get("Selectivity / %", [])))
    performance_count = conversion_count + selectivity_count
    return (catalyst_count > 1 and performance_count >= 1) or performance_count > 1


def extract_text_evidence(doc: dict) -> list[FieldEvidence]:
    """从整页文本中抽取字段证据。

    参数:
        doc: parse_pdf.py 生成的 parsed document。

    返回:
        FieldEvidence 列表。

    说明:
        当前主流程主要使用 candidate window 抽取；该函数更多用于调试或 fallback。
    """
    paper_id = doc["paper_id"]
    evidence_list: list[FieldEvidence] = []

    for page in doc["text_pages"]:
        page_number = page["page"]
        text = clean_text(page.get("text", ""))
        if not text:
            continue

        field_matches = {
            field_name: list(FIELD_MATCHERS[field_name](text))
            for field_name in TARGET_COLUMNS
        }
        ambiguous_performance = is_ambiguous_performance_window(field_matches)
        for field_name in TARGET_COLUMNS:
            if ambiguous_performance and field_name in {"Catalyst", "Conversion / %", "Selectivity / %"}:
                continue
            for value, evidence in field_matches[field_name]:
                evidence_list.append(
                    FieldEvidence(
                        paper_id=paper_id,
                        field_name=field_name,
                        value=value,
                        raw_value=evidence,
                        source_type="text",
                        page=page_number,
                        evidence_text=evidence,
                        source_id=f"page_{page_number}",
                        confidence=0.5,
                        extractor="regex_text_v1",
                    )
                )

    return evidence_list


def extract_candidate_evidence(
    doc: dict,
    candidate_list: list[dict],
    label_field: str = "weak_label",
    allowed_labels: set[str] | None = None,
    confidence_field: str | None = None,
) -> list[FieldEvidence]:
    """从候选文本窗口中抽取字段证据。

    参数:
        doc: parse_pdf.py 生成的 parsed document。
        candidate_list: candidate_filter.py 或 scibert_filter.py 生成的候选窗口列表。
        label_field: 用哪个字段判断候选窗口标签，例如 ``weak_label`` 或 ``scibert_label``。
        allowed_labels: 允许进入抽取的标签集合。

    返回:
        FieldEvidence 列表。
    """
    paper_id = doc["paper_id"]
    evidence_list: list[FieldEvidence] = []
    allowed_labels = allowed_labels or {"relevant", "ambiguous"}

    for candidate in candidate_list:
        if candidate.get(label_field) not in allowed_labels:
            continue

        confidence = 0.55
        if confidence_field:
            raw_confidence = candidate.get(confidence_field)
            if isinstance(raw_confidence, (int, float)):
                confidence = float(raw_confidence)

        page_number = candidate["page"]
        text = clean_text(candidate.get("text", ""))
        if not text:
            continue

        field_matches = {
            field_name: list(FIELD_MATCHERS[field_name](text))
            for field_name in TARGET_COLUMNS
        }
        ambiguous_performance = is_ambiguous_performance_window(field_matches)
        for field_name in TARGET_COLUMNS:
            if ambiguous_performance and field_name in {"Catalyst", "Conversion / %", "Selectivity / %"}:
                continue
            for value, evidence in field_matches[field_name]:
                evidence_list.append(
                    FieldEvidence(
                        paper_id=paper_id,
                        field_name=field_name,
                        value=value,
                        raw_value=evidence,
                        source_type="text",
                        page=page_number,
                        evidence_text=evidence,
                        source_id=candidate["candidate_id"],
                        confidence=confidence,
                        extractor=f"regex_text_{label_field}_candidates_v1",
                    )
                )

    return evidence_list


def deduplicate_evidence(evidence_list: list[FieldEvidence]) -> list[FieldEvidence]:
    """去除重叠候选窗口造成的重复字段证据。

    参数:
        evidence_list: 原始 FieldEvidence 列表。

    返回:
        去重后的 FieldEvidence 列表。
    """
    seen: set[tuple[str, str | None, int | None, str]] = set()
    unique_list: list[FieldEvidence] = []
    for record in evidence_list:
        key = (
            record.field_name,
            record.value,
            record.page,
            clean_text(record.evidence_text).lower(),
        )
        if key in seen:
            continue
        seen.add(key)
        unique_list.append(record)
    return unique_list


def main() -> None:
    """命令行入口，用于单独测试文本字段抽取模块。"""
    parser = argparse.ArgumentParser(description="Extract field evidence from parsed PDF text.")
    parser.add_argument("--parsed", type=Path, required=True, help="Parsed PDF JSON file.")
    parser.add_argument(
        "--candidates",
        type=Path,
        default=None,
        help="Optional candidate windows JSON file. If provided, extraction uses relevant/ambiguous windows.",
    )
    parser.add_argument(
        "--scibert-candidates",
        type=Path,
        default=None,
        help="Optional SciBERT-labelled candidates JSON. Uses scibert_label=relevant windows.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output JSON path. Defaults to <parsed stem>_text_evidence.json.",
    )
    args = parser.parse_args()

    doc = json.loads(args.parsed.read_text(encoding="utf-8"))
    if args.scibert_candidates:
        candidate_list = json.loads(args.scibert_candidates.read_text(encoding="utf-8"))
        evidence_list = extract_candidate_evidence(
            doc,
            candidate_list,
            label_field="scibert_label",
            allowed_labels={"relevant"},
        )
        mode_suffix = "scibert_text_evidence"
    elif args.candidates:
        candidate_list = json.loads(args.candidates.read_text(encoding="utf-8"))
        evidence_list = extract_candidate_evidence(doc, candidate_list)
        mode_suffix = "candidate_text_evidence"
    else:
        evidence_list = extract_text_evidence(doc)
        mode_suffix = "text_evidence"
    evidence_list = deduplicate_evidence(evidence_list)

    out_path = args.out or args.parsed.with_name(f"{args.parsed.stem}_{mode_suffix}.json")
    out_path.write_text(
        json.dumps([record.to_dict() for record in evidence_list], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"Input: {args.parsed}")
    print(f"Field evidence records: {len(evidence_list)}")
    print(f"Output: {out_path}")
    by_field: dict[str, int] = {}
    for record in evidence_list:
        by_field[record.field_name] = by_field.get(record.field_name, 0) + 1
    for field_name in TARGET_COLUMNS:
        print(f"  - {field_name}: {by_field.get(field_name, 0)}")


if __name__ == "__main__":
    main()
