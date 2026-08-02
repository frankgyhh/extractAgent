"""Typed field values emitted by extraction and validation components."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.enums import FlowPhase


class TextValue(StrictSchema):
    kind: Literal["text"] = "text"
    raw_value: str = Field(min_length=1)
    normalized_value: str | None = None


class QuantityValue(StrictSchema):
    kind: Literal["quantity"] = "quantity"
    raw_value: str = Field(min_length=1)
    value: float | None = None
    unit: str | None = None
    normalized_value: float | None = None
    normalized_unit: str | None = None

    @model_validator(mode="after")
    def normalized_value_requires_unit(self) -> QuantityValue:
        if self.normalized_value is not None and not self.normalized_unit:
            raise ValueError("normalized_unit is required with normalized_value")
        return self


class GasComponent(StrictSchema):
    name: str = Field(min_length=1)
    value: float | None = Field(default=None, ge=0)
    unit: str | None = None
    is_balance: bool = False


class CompositionValue(StrictSchema):
    kind: Literal["composition"] = "composition"
    raw_value: str = Field(min_length=1)
    components: list[GasComponent] = Field(min_length=1)
    basis: str | None = None


class FlowValue(StrictSchema):
    kind: Literal["flow"] = "flow"
    raw_value: str = Field(min_length=1)
    value: float | None = Field(default=None, ge=0)
    unit: str | None = None
    phase: FlowPhase = FlowPhase.UNKNOWN
    component: str | None = None
    at_standard_conditions: bool | None = None
    standard_temperature_k: float | None = Field(default=None, gt=0)
    standard_pressure_bar: float | None = Field(default=None, gt=0)


FieldValue = Annotated[
    TextValue | QuantityValue | CompositionValue | FlowValue,
    Field(discriminator="kind"),
]
