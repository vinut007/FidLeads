"""Auth schemas."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, EmailStr, Field


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=128)
    organization_name: str | None = Field(default=None, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


class GuestRedeemIn(BaseModel):
    code: str


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class UserOut(BaseModel):
    id: str
    email: str
    full_name: str
    created_at: datetime
    is_guest: bool = False

    model_config = {"from_attributes": True}


class OrganizationOut(BaseModel):
    id: str
    name: str
    slug: str

    model_config = {"from_attributes": True}


class SubscriptionBrief(BaseModel):
    plan_code: str
    plan_name: str
    status: str
    current_period_end: datetime | None = None
    cancel_at_period_end: bool = False


class CreditsBrief(BaseModel):
    granted: int
    consumed: int
    available: int
    period_start: date | None = None  # noqa: F821 - fixed below
    unlimited: bool = False


class MeOut(BaseModel):
    user: UserOut
    organization: OrganizationOut
    role: str
    subscription: SubscriptionBrief | None = None
    credits: CreditsBrief | None = None
    payments_configured: bool = False
