"""Shared and tool/job schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.config import settings


class MessageOut(BaseModel):
    message: str


class ModuleOut(BaseModel):
    id: str
    name: str
    phase: int
    icon: str
    description: str
    available_tool_count: int = 0
    tools: list[dict[str, Any]] = []


class ToolOut(BaseModel):
    id: str
    module: str
    name: str
    phase: int
    available: bool
    description: str
    credits_per_record: int = 0
    input: dict[str, Any] = {}
    config_schema: dict[str, Any] = {}
    # Server's upload cap, exposed so the UI never hardcodes a stale number.
    max_upload_mb: int = Field(default_factory=lambda: settings.MAX_UPLOAD_MB)


class JobOut(BaseModel):
    id: str
    tool: str
    name: str
    status: str
    total_records: int
    processed_records: int
    failed_records: int
    progress: float
    batch_count: int
    credits_consumed: int
    error: str | None = None
    output_file_id: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None

    model_config = {"from_attributes": True}


class JobListOut(BaseModel):
    items: list[JobOut]
    total: int


class RunToolOut(BaseModel):
    job: JobOut
    message: str = "Job created."


class DashboardSummaryOut(BaseModel):
    total_projects: int
    total_records_processed: int
    businesses_discovered: int
    emails_extracted: int
    emails_verified: int
    files_processed: int
    active_jobs: int
    credits_granted: int
    credits_consumed: int
    credits_available: int
    credits_period_start: str | None = None
    credits_unlimited: bool = False
    recent_activities: list[dict[str, Any]] = []
    processing_history: list[dict[str, Any]] = []
    usage_series: list[dict[str, Any]] = []


class PlanOut(BaseModel):
    id: str
    code: str
    name: str
    description: str | None = None
    price_inr: float
    gst_percent: float
    monthly_credits: int
    features: list[str] = []
    is_active: bool = True

    model_config = {"from_attributes": True}


class CheckoutIn(BaseModel):
    plan_code: str = Field(min_length=1, max_length=32)


class CheckoutOut(BaseModel):
    provider: str = "razorpay"
    subscription_id: str | None = None
    checkout_url: str | None = None
    short_url: str | None = None
    amount_inr: float = 0
    message: str | None = None


class CancelIn(BaseModel):
    at_period_end: bool = True


class UsageOut(BaseModel):
    plan_code: str
    granted: int
    consumed: int
    available: int
    period_start: str | None = None
    period_end: str | None = None
    jobs_this_month: int
    records_this_month: int
    unlimited: bool = False


class NotificationOut(BaseModel):
    id: str
    type: str
    title: str
    body: str | None = None
    link: str | None = None
    is_read: bool
    created_at: datetime

    model_config = {"from_attributes": True}
