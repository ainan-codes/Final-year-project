"""Reports API endpoints for generation, editing, binary PDF download, HTML preview, and QR verification."""

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import HTMLResponse

from app.api.deps import CurrentUser, DBSession
from app.schemas.report import (
    ReportGenerateResponse,
    ReportListResponse,
    ReportRequest,
    ReportResponse,
    ReportUpdate,
)
from app.services.report import ReportService

router = APIRouter(prefix="/reports", tags=["Reports"])


@router.post("/generate", response_model=ReportGenerateResponse, status_code=status.HTTP_201_CREATED)
async def generate_report(
    request: ReportRequest,
    current_user: CurrentUser,
    db: DBSession,
):
    """Generate a PDF + HTML clinical report for a consultation visit."""
    service = ReportService(db)
    try:
        report = await service.generate_report(request, current_user.id)
    except PermissionError as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )

    return ReportGenerateResponse(
        report_id=report.id,
        report_number=report.report_number,
        download_url=f"/api/v1/reports/{report.id}/download",
        preview_url=f"/api/v1/reports/{report.id}/preview",
        expires_at=report.expires_at,
    )


@router.get("", response_model=ReportListResponse)
async def list_reports(
    current_user: CurrentUser,
    db: DBSession,
    visit_id: Optional[UUID] = Query(None),
    patient_id: Optional[UUID] = Query(None),
    report_type: Optional[str] = Query(None, pattern="^(full|prescription|diet|care)(_only)?$"),
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
):
    """List clinical reports with real database pagination, search, and filters."""
    service = ReportService(db)
    results, total = await service.list_reports(
        doctor_id=current_user.id,
        visit_id=visit_id,
        patient_id=patient_id,
        status_filter=status_filter,
        report_type=report_type,
        search=search,
        skip=skip,
        limit=limit,
    )
    return ReportListResponse(
        results=results,
        total=total,
        skip=skip,
        limit=limit,
    )


@router.get("/verify/{report_number}")
async def verify_report(
    report_number: str,
    db: DBSession,
):
    """Verify public authenticity of a generated report by its report_number (QR landing check)."""
    service = ReportService(db)
    report = await service.get_report_by_number(report_number)

    if not report:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found",
        )

    visit = report.visit
    patient = visit.patient if visit else None
    doctor = visit.doctor if visit else None

    return {
        "valid": True,
        "report_id": str(report.id),
        "report_number": report.report_number,
        "report_type": report.report_type,
        "status": report.status,
        "signed": report.status == "signed",
        "generated_at": report.created_at.isoformat() if report.created_at else None,
        "visit_date": visit.visit_date.isoformat() if visit and visit.visit_date else None,
        "patient_name": patient.name if patient else None,
        "patient_id_code": patient.patient_id if patient else None,
        "doctor_name": doctor.name if doctor else None,
        "hospital_name": doctor.hospital_name if doctor else None,
        "diagnosis": visit.diagnosis if visit else None,
        "chief_complaint": visit.chief_complaint if visit else None,
        "checksum": report.checksum,
        "checksum_valid": bool(report.checksum and len(report.checksum) == 64),
    }


def _assert_report_owner(report, user_id: UUID) -> None:
    if report.visit and report.visit.doctor_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this clinical report",
        )


@router.get("/{report_id}", response_model=ReportResponse)
async def get_report(
    report_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
):
    """Get complete hydrated report details by ID."""
    service = ReportService(db)
    report = await service.get_report(report_id)
    if not report:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Report {report_id} not found",
        )
    _assert_report_owner(report, current_user.id)
    return service.to_response(report)


@router.patch("/{report_id}", response_model=ReportResponse)
@router.put("/{report_id}", response_model=ReportResponse)
async def update_report(
    report_id: UUID,
    data: ReportUpdate,
    current_user: CurrentUser,
    db: DBSession,
):
    """Persist clinician edits to diagnosis, vitals, prescribed tablets, X times/day, diet, care, and regenerate PDF."""
    service = ReportService(db)
    existing = await service.get_report(report_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Report {report_id} not found",
        )
    _assert_report_owner(existing, current_user.id)
    updated = await service.update_report(report_id, data)
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Report {report_id} not found",
        )
    return updated


@router.get("/{report_id}/download")
async def download_report(
    report_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
):
    """Stream actual binary PDF file for a report."""
    service = ReportService(db)
    existing = await service.get_report(report_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Report {report_id} not found or PDF unavailable",
        )
    _assert_report_owner(existing, current_user.id)
    downloaded = await service.download_report_bytes(report_id)
    if not downloaded:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Report {report_id} not found or PDF unavailable",
        )

    pdf_bytes, filename = downloaded
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(pdf_bytes)),
        },
    )


@router.get("/{report_id}/preview", response_class=HTMLResponse)
async def preview_report(
    report_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
):
    """Get rendered HTML preview for a report."""
    service = ReportService(db)
    existing = await service.get_report(report_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Report {report_id} not found",
        )
    _assert_report_owner(existing, current_user.id)
    html = await service.get_preview_html(report_id)
    if not html:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Report {report_id} not found",
        )
    return HTMLResponse(content=html)


@router.delete("/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_report(
    report_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
):
    """Delete a report."""
    service = ReportService(db)
    existing = await service.get_report(report_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Report {report_id} not found",
        )
    _assert_report_owner(existing, current_user.id)
    await service.delete_report(report_id)
    return None


@router.post("/visit/{visit_id}/generate-all")
async def generate_all_reports_for_visit(
    visit_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
):
    """Generate full, prescription-only, and diet reports for a visit."""
    service = ReportService(db)
    report_types = ["full", "prescription", "diet"]
    generated = []

    for rtype in report_types:
        try:
            req = ReportRequest(visit_id=visit_id, report_type=rtype)
            report = await service.generate_report(req, current_user.id)
            generated.append(
                {
                    "type": rtype,
                    "report_id": str(report.id),
                    "report_number": report.report_number,
                }
            )
        except PermissionError as e:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(e),
            )
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(e),
            )

    return {
        "visit_id": str(visit_id),
        "reports": generated,
    }
