"""Canonical extraction fields and natural-language alias registry."""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import ConfigDict

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.enums import FieldCategory, ValueKind


class FieldName(StrEnum):
    EXPERIMENT_LABEL = "experiment_label"
    CATALYST = "catalyst"
    CATALYST_CHARGE = "catalyst_charge"
    METAL_LOADING = "metal_loading"
    REACTANT = "reactant"
    PRODUCT = "product"
    SOLVENT = "solvent"
    REACTION_TIME = "reaction_time"
    TEMPERATURE = "temperature"
    PRESSURE = "pressure"
    GAS_COMPOSITION = "gas_composition"
    FLOW_RATE = "flow_rate"
    LHSV = "lhsv"
    GHSV = "ghsv"
    WHSV = "whsv"
    YIELD = "yield"
    CONVERSION = "conversion"
    SELECTIVITY = "selectivity"
    MASS_ACTIVITY = "mass_activity"
    TON = "ton"
    TOF = "tof"


class FieldDefinition(StrictSchema):
    """Human and machine-readable definition for a supported field."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        frozen=True,
    )

    name: FieldName
    label: str
    category: FieldCategory
    value_kind: ValueKind
    description: str
    aliases: tuple[str, ...]
    default_unit: str | None = None
    allowed_units: tuple[str, ...] = ()


def _definition(
    name: FieldName,
    label: str,
    category: FieldCategory,
    value_kind: ValueKind,
    description: str,
    aliases: tuple[str, ...],
    default_unit: str | None = None,
    allowed_units: tuple[str, ...] = (),
) -> FieldDefinition:
    return FieldDefinition(
        name=name,
        label=label,
        category=category,
        value_kind=value_kind,
        description=description,
        aliases=(name.value, label, *aliases),
        default_unit=default_unit,
        allowed_units=allowed_units,
    )


FIELD_REGISTRY: dict[FieldName, FieldDefinition] = {
    FieldName.EXPERIMENT_LABEL: _definition(
        FieldName.EXPERIMENT_LABEL,
        "Experiment label",
        FieldCategory.IDENTITY,
        ValueKind.TEXT,
        "Table entry, run, sample, or experiment identifier.",
        ("entry", "run", "sample id", "experiment id", "实验编号", "实验标签"),
    ),
    FieldName.CATALYST: _definition(
        FieldName.CATALYST,
        "Catalyst",
        FieldCategory.CATALYST,
        ValueKind.TEXT,
        "Catalyst material including active phase and support.",
        ("catalyst material", "catalyst name", "催化剂", "催化剂名称"),
    ),
    FieldName.CATALYST_CHARGE: _definition(
        FieldName.CATALYST_CHARGE,
        "Catalyst charge",
        FieldCategory.CATALYST,
        ValueKind.QUANTITY,
        "Mass of catalyst physically charged into the experiment.",
        ("loading / g", "catalyst loading / g", "catalyst mass", "charge", "投料量", "催化剂用量"),
        "g",
        ("mg", "g", "kg"),
    ),
    FieldName.METAL_LOADING: _definition(
        FieldName.METAL_LOADING,
        "Metal loading",
        FieldCategory.CATALYST,
        ValueKind.QUANTITY,
        "Amount of metal in the catalyst, normally reported as a mass percentage.",
        ("metal content", "metal wt%", "metal loading wt%", "负载量", "金属负载量"),
        "wt.%",
        ("wt.%", "wt%", "mass%", "%"),
    ),
    FieldName.REACTANT: _definition(
        FieldName.REACTANT,
        "Reactant",
        FieldCategory.IDENTITY,
        ValueKind.TEXT,
        "Starting material consumed by the reaction.",
        ("feed", "substrate", "starting material", "反应物", "原料"),
    ),
    FieldName.PRODUCT: _definition(
        FieldName.PRODUCT,
        "Product",
        FieldCategory.IDENTITY,
        ValueKind.TEXT,
        "Product associated with yield or selectivity.",
        ("desired product", "target product", "产物", "目标产物"),
    ),
    FieldName.SOLVENT: _definition(
        FieldName.SOLVENT,
        "Solvent",
        FieldCategory.CONDITION,
        ValueKind.TEXT,
        "Liquid medium used for the reaction.",
        ("reaction solvent", "medium", "溶剂", "反应介质"),
    ),
    FieldName.REACTION_TIME: _definition(
        FieldName.REACTION_TIME,
        "Reaction time",
        FieldCategory.CONDITION,
        ValueKind.QUANTITY,
        "Duration or residence time of the experiment.",
        ("duration", "residence time", "time on stream", "反应时间", "停留时间"),
        "h",
        ("s", "min", "h", "d"),
    ),
    FieldName.TEMPERATURE: _definition(
        FieldName.TEMPERATURE,
        "Temperature",
        FieldCategory.CONDITION,
        ValueKind.QUANTITY,
        "Reaction temperature.",
        ("temperature / k", "reaction temperature", "temp", "温度", "反应温度"),
        "K",
        ("K", "°C", "C", "°F", "F"),
    ),
    FieldName.PRESSURE: _definition(
        FieldName.PRESSURE,
        "Pressure",
        FieldCategory.CONDITION,
        ValueKind.QUANTITY,
        "Operating or reactant partial pressure.",
        ("operating pressure", "reaction pressure", "压力", "反应压力"),
        "bar",
        ("Pa", "kPa", "MPa", "bar", "atm", "psi"),
    ),
    FieldName.GAS_COMPOSITION: _definition(
        FieldName.GAS_COMPOSITION,
        "Gas mix",
        FieldCategory.CONDITION,
        ValueKind.COMPOSITION,
        "Gas-feed components, fractions, and balance gas.",
        ("gas mixture", "feed composition", "gas composition", "气体组成", "气氛"),
    ),
    FieldName.FLOW_RATE: _definition(
        FieldName.FLOW_RATE,
        "Flow rate",
        FieldCategory.CONDITION,
        ValueKind.FLOW,
        "Gas or liquid feed rate with phase, component, and standard-state context.",
        ("flow rate / ml min-1", "feed rate", "sccm", "流速", "进料流量"),
        "mL min-1",
        ("mL min-1", "mL h-1", "L min-1", "g min-1", "g h-1", "sccm"),
    ),
    FieldName.LHSV: _definition(
        FieldName.LHSV,
        "LHSV",
        FieldCategory.CONDITION,
        ValueKind.QUANTITY,
        "Liquid hourly space velocity.",
        ("liquid hourly space velocity", "液时空速"),
        "h-1",
        ("h-1", "min-1", "mL h-1 g-1"),
    ),
    FieldName.GHSV: _definition(
        FieldName.GHSV,
        "GHSV",
        FieldCategory.CONDITION,
        ValueKind.QUANTITY,
        "Gas hourly space velocity.",
        ("gas hourly space velocity", "气时空速"),
        "h-1",
        ("h-1", "min-1", "mL h-1 g-1"),
    ),
    FieldName.WHSV: _definition(
        FieldName.WHSV,
        "WHSV",
        FieldCategory.CONDITION,
        ValueKind.QUANTITY,
        "Weight hourly space velocity.",
        ("weight hourly space velocity", "质量空速"),
        "h-1",
        ("h-1", "min-1", "g h-1 g-1"),
    ),
    FieldName.YIELD: _definition(
        FieldName.YIELD,
        "Yield",
        FieldCategory.PERFORMANCE,
        ValueKind.QUANTITY,
        "Fraction of starting material converted to a specified product.",
        ("yield / %", "product yield", "收率", "产率"),
        "%",
        ("%", "fraction"),
    ),
    FieldName.CONVERSION: _definition(
        FieldName.CONVERSION,
        "Conversion",
        FieldCategory.PERFORMANCE,
        ValueKind.QUANTITY,
        "Fraction of starting material consumed.",
        ("conversion / %", "reactant conversion", "转化率"),
        "%",
        ("%", "fraction"),
    ),
    FieldName.SELECTIVITY: _definition(
        FieldName.SELECTIVITY,
        "Selectivity",
        FieldCategory.PERFORMANCE,
        ValueKind.QUANTITY,
        "Fraction of products corresponding to a specified product.",
        ("selectivity / %", "product selectivity", "选择性"),
        "%",
        ("%", "fraction"),
    ),
    FieldName.MASS_ACTIVITY: _definition(
        FieldName.MASS_ACTIVITY,
        "Mass activity",
        FieldCategory.PERFORMANCE,
        ValueKind.QUANTITY,
        "Reaction rate normalized by catalyst or active-metal mass.",
        ("mass-specific activity", "specific activity", "质量活性", "质量比活性"),
        None,
        ("g g-1 h-1", "mol g-1 h-1", "mmol g-1 h-1"),
    ),
    FieldName.TON: _definition(
        FieldName.TON,
        "TON",
        FieldCategory.PERFORMANCE,
        ValueKind.QUANTITY,
        "Turnover number over the catalyst lifetime.",
        ("turnover number", "周转数"),
        "1",
        ("1", "dimensionless"),
    ),
    FieldName.TOF: _definition(
        FieldName.TOF,
        "TOF",
        FieldCategory.PERFORMANCE,
        ValueKind.QUANTITY,
        "Turnover frequency per active site and time.",
        ("turnover frequency", "周转频率"),
        "h-1",
        ("s-1", "min-1", "h-1"),
    ),
}


def normalize_field_alias(value: str) -> str:
    """Normalize punctuation and spacing without changing chemical content."""

    normalized = value.casefold().strip()
    normalized = normalized.replace("⁻", "-").replace("\u2212", "-").replace("_", " ")
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized


def _build_alias_index() -> dict[str, FieldName]:
    index: dict[str, FieldName] = {}
    for name, definition in FIELD_REGISTRY.items():
        for alias in definition.aliases:
            key = normalize_field_alias(alias)
            existing = index.get(key)
            if existing is not None and existing != name:
                raise RuntimeError(f"Duplicate field alias {alias!r}: {existing} vs {name}")
            index[key] = name
    return index


FIELD_ALIAS_INDEX = _build_alias_index()


def resolve_field_name(value: str | FieldName) -> FieldName | None:
    """Resolve a canonical name or supported English/Chinese alias."""

    if isinstance(value, FieldName):
        return value
    return FIELD_ALIAS_INDEX.get(normalize_field_alias(value))


def get_field_definition(value: str | FieldName) -> FieldDefinition | None:
    resolved = resolve_field_name(value)
    return FIELD_REGISTRY.get(resolved) if resolved is not None else None
