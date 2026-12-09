"""Входные модели. SQL-схема и ограничения — database/schema.sql."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Login(Input):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class Confirmation(Input):
    merchant_raw: str = Field(min_length=1, max_length=200)
    amount_kopecks: StrictInt = Field(gt=0, le=100_000_000_000)
    purchased_at: date
    category_id: StrictInt = Field(gt=0)
    employee_comment: str = Field(default="", max_length=1000)


class Decision(Input):
    status: Literal["approved", "rejected"]
    reason: str = Field(min_length=3, max_length=1000)
    included_item_ids: list[StrictInt] | None = None


class RegistryPeriod(Input):
    period_start: date
    period_end: date


class MissingReceipt(Input):
    amount_kopecks: StrictInt = Field(gt=0, le=100_000_000_000)
    purchased_at: date
    employee_comment: str = Field(min_length=3, max_length=1000)
