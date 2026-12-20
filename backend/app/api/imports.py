from __future__ import annotations

from typing import Annotated, Literal
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import ImportHistory, User
from app.schemas import (
    ImportConfirmRequest,
    ImportHistoryItem,
    ImportPreviewResponse,
    ValidationErrorItem,
)
from app.security import get_current_user, require_admin
from app.services.csv_import import confirm_csv_import, get_template_csv, preview_csv_import

router = APIRouter(prefix="/api/imports", tags=["imports"])


@router.get("/templates/{import_type}")
def download_template(
    import_type: Literal["sales", "inventory"],
    _: Annotated[User, Depends(get_current_user)],
    sample: bool = Query(default=False),
) -> PlainTextResponse:
    csv_text, filename = get_template_csv(import_type, sample=sample)
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/preview", response_model=ImportPreviewResponse)
async def preview_import(
    admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    import_type: Literal["sales", "inventory"] = Form(...),
    file: UploadFile = File(...),
) -> ImportPreviewResponse:
    content = await file.read()
    if not content.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": "Uploaded CSV file is empty.", "code": "EMPTY_FILE"},
        )
    imp = preview_csv_import(
        db=db,
        filename=file.filename or f"{import_type}.csv",
        content_bytes=content,
        import_type=import_type,
        user_id=admin.id,
    )
    return ImportPreviewResponse(
        import_id=imp.id,
        filename=imp.filename,
        import_type=imp.import_type,
        total_rows=imp.total_rows,
        valid_rows=imp.valid_rows,
        error_rows=imp.error_rows,
        errors=[ValidationErrorItem(**e) for e in imp.errors_json],
        summary=imp.summary_json,
        can_confirm=imp.valid_rows > 0 and imp.error_rows == 0,
    )


@router.post("/confirm", response_model=ImportHistoryItem)
def confirm_import(
    payload: ImportConfirmRequest,
    admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> ImportHistoryItem:
    try:
        imp = confirm_csv_import(
            db,
            import_id=payload.import_id,
            user_id=admin.id,
            idempotency_key=payload.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": str(exc), "code": "IMPORT_CONFIRM_INVALID"},
        ) from exc

    return ImportHistoryItem(
        id=imp.id,
        filename=imp.filename,
        import_type=imp.import_type,
        status=imp.status,
        total_rows=imp.total_rows,
        valid_rows=imp.valid_rows,
        error_rows=imp.error_rows,
        inserted_rows=imp.inserted_rows,
        updated_rows=imp.updated_rows,
        dataset_version_tag=imp.dataset_version.version_tag if imp.dataset_version else None,
        uploaded_by_email=imp.uploaded_by.email if imp.uploaded_by else None,
        created_at=imp.created_at,
        completed_at=imp.completed_at,
        summary_json=imp.summary_json,
    )


@router.get("/history", response_model=list[ImportHistoryItem])
def get_import_history(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=25, ge=1, le=100),
) -> list[ImportHistoryItem]:
    rows = db.scalars(
        select(ImportHistory).order_by(ImportHistory.created_at.desc(), ImportHistory.id.desc()).limit(limit)
    ).all()
    return [
        ImportHistoryItem(
            id=r.id,
            filename=r.filename,
            import_type=r.import_type,
            status=r.status,
            total_rows=r.total_rows,
            valid_rows=r.valid_rows,
            error_rows=r.error_rows,
            inserted_rows=r.inserted_rows,
            updated_rows=r.updated_rows,
            dataset_version_tag=r.dataset_version.version_tag if r.dataset_version else None,
            uploaded_by_email=r.uploaded_by.email if r.uploaded_by else None,
            created_at=r.created_at,
            completed_at=r.completed_at,
            summary_json=r.summary_json,
        )
        for r in rows
    ]
