"""Dashboard summary — every number comes from real application data."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter
from sqlalchemy import func, select

from app.core.config import settings
from app.core.deps import CurrentOrg, DbDep
from app.models import (
    AuditLog,
    BusinessRecord,
    ExtractedContact,
    FileObject,
    ProcessingJob,
    Project,
)
from app.schemas.common import DashboardSummaryOut

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@router.get("/summary", response_model=DashboardSummaryOut)
def summary(db: DbDep, pair: CurrentOrg) -> DashboardSummaryOut:
    _, org = pair
    org_id = org.id

    def count(model, *filters) -> int:
        return db.execute(
            select(func.count()).select_from(model).where(model.organization_id == org_id, *filters)
        ).scalar_one()

    total_projects = count(Project, Project.status == "active")
    businesses = count(BusinessRecord)
    emails_extracted = count(ExtractedContact, ExtractedContact.email.is_not(None))
    emails_verified = count(
        ExtractedContact,
        ExtractedContact.email.is_not(None),
        ExtractedContact.verified_status.in_(["valid"]),
    )
    files_processed = count(FileObject, FileObject.kind == "output")
    active_jobs = count(
        ProcessingJob, ProcessingJob.status.in_(["queued", "running"])
    )
    total_records = db.execute(
        select(func.coalesce(func.sum(ProcessingJob.processed_records), 0)).where(
            ProcessingJob.organization_id == org_id
        )
    ).scalar_one()

    # --- credits for the current period ---
    from app.services import billing as billing_service

    sub = billing_service.active_subscription(db, org_id)
    plan = None
    if sub:
        from app.models import Plan

        plan = db.get(Plan, sub.plan_id)
    credit = billing_service.ensure_credits(db, org_id, plan)

    # --- recent activities ---
    activities = db.execute(
        select(AuditLog)
        .where(AuditLog.organization_id == org_id)
        .order_by(AuditLog.created_at.desc())
        .limit(8)
    ).scalars().all()
    recent = [
        {
            "action": a.action,
            "target_type": a.target_type,
            "target_id": a.target_id,
            "created_at": a.created_at.isoformat(),
            "metadata": a.metadata_json,
        }
        for a in activities
    ]

    # --- processing history ---
    history_jobs = db.execute(
        select(ProcessingJob)
        .where(ProcessingJob.organization_id == org_id)
        .order_by(ProcessingJob.created_at.desc())
        .limit(10)
    ).scalars().all()
    history = [
        {
            "id": j.id,
            "tool": j.tool,
            "name": j.name,
            "status": j.status,
            "total_records": j.total_records,
            "processed_records": j.processed_records,
            "failed_records": j.failed_records,
            "progress": j.progress,
            "created_at": j.created_at.isoformat(),
            "finished_at": j.finished_at.isoformat() if j.finished_at else None,
        }
        for j in history_jobs
    ]

    # --- usage over the last 14 days (real job data) ---
    since = _utcnow() - timedelta(days=13)
    daily = db.execute(
        select(
            func.date(ProcessingJob.finished_at).label("day"),
            func.count(ProcessingJob.id),
            func.coalesce(func.sum(ProcessingJob.processed_records), 0),
        )
        .where(
            ProcessingJob.organization_id == org_id,
            ProcessingJob.finished_at.is_not(None),
            ProcessingJob.finished_at >= since,
        )
        .group_by("day")
        .order_by("day")
    ).all()
    series_map = {str(day): {"date": str(day), "jobs": int(j), "records": int(r)} for day, j, r in daily}
    series = []
    for i in range(14):
        day = (since + timedelta(days=i)).date().isoformat()
        series.append(series_map.get(day, {"date": day, "jobs": 0, "records": 0}))

    return DashboardSummaryOut(
        total_projects=total_projects,
        total_records_processed=int(total_records),
        businesses_discovered=businesses,
        emails_extracted=emails_extracted,
        emails_verified=emails_verified,
        files_processed=files_processed,
        active_jobs=active_jobs,
        credits_granted=credit.granted,
        credits_consumed=credit.consumed,
        credits_available=credit.available,
        credits_period_start=credit.period_start.isoformat(),
        credits_unlimited=settings.UNLIMITED_CREDITS,
        recent_activities=recent,
        processing_history=history,
        usage_series=series,
    )
