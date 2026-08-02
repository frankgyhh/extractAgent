"""Shared Pydantic configuration for all ChemExtract contracts."""

from pydantic import BaseModel, ConfigDict


class StrictSchema(BaseModel):
    """Reject unknown fields and validate assignments after construction."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
    )
