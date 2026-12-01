from datetime import datetime
from typing import Optional
import uuid

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


SIMPLE_COW_FIELDS = (
    "purchase_date",
    "description",
    "weight",
    "birth_date",
    "color",
    "marking",
    "breed",
    "ownership",
    "insemination",
    "child_birth",
    "notes",
)


class SimpleCowBase(BaseModel):
    purchase_date: Optional[str] = None
    description: Optional[str] = None
    weight: Optional[str] = None
    birth_date: Optional[str] = None
    color: Optional[str] = None
    marking: Optional[str] = None
    breed: Optional[str] = None
    ownership: Optional[str] = None
    insemination: Optional[str] = None
    child_birth: Optional[str] = None
    notes: Optional[str] = None

    @field_validator("*", mode="before")
    @classmethod
    def normalize_blank_strings(cls, value):
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class SimpleCowCreate(SimpleCowBase):
    @model_validator(mode="after")
    def require_at_least_one_field(self):
        if not any(getattr(self, field) is not None for field in SIMPLE_COW_FIELDS):
            raise ValueError("Please fill in at least one field before saving.")
        return self


class SimpleCowUpdate(SimpleCowBase):
    pass


class SimpleCowRead(SimpleCowBase):
    simple_cow_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
