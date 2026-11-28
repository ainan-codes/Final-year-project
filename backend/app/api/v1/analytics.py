"""Clinical practice analytics endpoints backed by real database queries."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DBSession
from app.models.patient import Patient
from app.models.prescription import Prescription
from app.models.recording import Recording
from app.models.report import Report
from app.models.visit import Visit

router = APIRouter(prefix="/analytics", tags=["Analytics"])


@router.get("/summary")
async def get_analytics_summary(
    current_user: CurrentUser,
    db: DBSession,
    range_period: str = Query("30d", alias="range", pattern="^(7d|30d|90d|all)$"),
) -> dict[str, Any]:
    """Aggregate real consultation, transcription, prescription, and report telemetry."""
    days = {"7d": 7, "30d": 30, "90d": 90}.get(range_period, 3650)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    total_patients = (
        await db.execute(select(func.count(Patient.id)).where(Patient.status != "archived"))
    ).scalar() or 0
    active_patients = (
        await db.execute(select(func.count(Patient.id)).where(Patient.status == "active"))
    ).scalar() or 0

    visits_res = await db.execute(
        select(Visit)
        .options(selectinload(Visit.prescription), selectinload(Visit.recording), selectinload(Visit.reports))
        .where(Visit.doctor_id == current_user.id, Visit.visit_date >= cutoff)
        .order_by(Visit.visit_date.asc())
    )
    visits = list(visits_res.scalars().all())

    all_visits_count = (
        await db.execute(select(func.count(Visit.id)).where(Visit.doctor_id == current_user.id))
    ).scalar() or 0
    completed_visits = sum(1 for v in visits if v.status == "completed")
    today_visits = sum(
        1
        for v in visits
        if v.visit_date and (
            v.visit_date if v.visit_date.tzinfo else v.visit_date.replace(tzinfo=timezone.utc)
        ) >= today_start
    )

    reports_res = await db.execute(
        select(Report)
        .join(Visit, Report.visit_id == Visit.id)
        .where(Visit.doctor_id == current_user.id, Report.created_at >= cutoff)
    )
    reports = list(reports_res.scalars().all())
    total_reports = len(reports)
    signed_reports = sum(1 for r in reports if r.status == "signed")

    rec_res = await db.execute(
        select(Recording).where(Recording.doctor_id == current_user.id, Recording.created_at >= cutoff)
    )
    recordings = list(rec_res.scalars().all())
    durations = [r.duration_seconds for r in recordings if r.duration_seconds and r.duration_seconds > 0]
    avg_dur_sec = round(sum(durations) / len(durations), 1) if durations else 0.0

    # Group visits & reports per calendar day
    day_buckets: dict[str, dict[str, int]] = defaultdict(lambda: {"visits": 0, "reports": 0})
    for v in visits:
        if v.visit_date:
            key = v.visit_date.strftime("%Y-%m-%d")
            day_buckets[key]["visits"] += 1
    for r in reports:
        if r.created_at:
            key = r.created_at.strftime("%Y-%m-%d")
            day_buckets[key]["reports"] += 1

    visits_by_day = [
        {"date": d, "visits": vals["visits"], "reports": vals["reports"]}
        for d, vals in sorted(day_buckets.items())
    ]

    # Language breakdown across recordings
    lang_counts = Counter((r.language or "en") for r in recordings)
    language_distribution = [
        {"language": lang, "count": cnt}
        for lang, cnt in lang_counts.most_common()
    ]

    # Top diagnoses and prescribed tablets
    diag_counts = Counter(
        v.diagnosis.strip()
        for v in visits
        if v.diagnosis and v.diagnosis.strip()
    )
    top_diagnoses = [
        {"diagnosis": diag, "count": cnt}
        for diag, cnt in diag_counts.most_common(6)
    ]

    rx_res = await db.execute(
        select(Prescription)
        .join(Visit, Prescription.visit_id == Visit.id)
        .where(Visit.doctor_id == current_user.id)
    )
    med_counts: Counter[str] = Counter()
    for rx in rx_res.scalars().all():
        for med in rx.medications or []:
            name = (med.get("name") or "").strip()
            if name:
                med_counts[name] += 1
    top_medications = [
        {"name": name, "count": cnt}
        for name, cnt in med_counts.most_common(8)
    ]

    return {
        "range": range_period,
        "total_patients": total_patients,
        "active_patients": active_patients,
        "total_visits": all_visits_count,
        "period_visits": len(visits),
        "completed_visits": completed_visits,
        "today_visits": today_visits,
        "total_reports": total_reports,
        "signed_reports": signed_reports,
        "total_recordings": len(recordings),
        "avg_recording_duration_seconds": avg_dur_sec,
        "avg_consultation_minutes": round(avg_dur_sec / 60.0, 1) if avg_dur_sec else 0.0,
        "visits_by_day": visits_by_day,
        "language_distribution": language_distribution,
        "top_diagnoses": top_diagnoses,
        "top_medications": top_medications,
    }
