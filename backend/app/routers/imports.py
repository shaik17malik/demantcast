from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.models import ImportHistory, User
from app.schemas import (
    ImportConfirmRequest,
    ImportHistoryItem,
    ImportPreviewResponse,
    ValidationErrorItem,
)
from app.security import get_current_user, require_analyst
from app.services.imports import (
    confirm_csv_import,
    generate_template_csv,
    preview_csv_import,
)

router = APIRouter(prefix="/api/imports", tags=["imports"])


def _to_history_item(h: ImportHistory) -> ImportHistoryItem:
    return ImportHistoryItem(
        id=h.id,
        filename=h.filename,
        import_type=h.import_type,
        status=h.status,
        total_rows=h.total_rows,
        valid_rows=h.valid_rows,
        error_rows=h.error_rows,
        inserted_rows=h.inserted_rows,
        updated_rows=h.updated_rows,
        dataset_version_tag=h.dataset_version.version_tag if h.dataset_version else None,
        uploaded_by_email=h.uploaded_by.email if h.uploaded_by else None,
        created_at=h.created_at,
        completed_at=h.completed_at,
        summary_json=h.summary_json or {},
    )


@router.post("/preview", response_model=ImportPreviewResponse)
async def preview_import(
    current_user: Annotated[User, Depends(require_analyst)],
    db: Annotated[Session, Depends(get_db)],
    file: UploadFile = File(...),
    import_type: str = Form(...),
) -> ImportPreviewResponse:
    content = await file.read()
    try:
        hist = preview_csv_import(
            db=db,
            filename=file.filename or "upload.csv",
            import_type=import_type,
            csv_bytes=content,
            uploaded_by_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return ImportPreviewResponse(
        import_id=hist.id,
        filename=hist.filename,
        import_type=hist.import_type,
        total_rows=hist.total_rows,
        valid_rows=hist.valid_rows,
        error_rows=hist.error_rows,
        errors=[ValidationErrorItem(**e) for e in (hist.errors_json or [])],
        summary=hist.summary_json or {},
        can_confirm=hist.valid_rows > 0,
    )


@router.post("/confirm", response_model=ImportHistoryItem)
def confirm_import(
    payload: ImportConfirmRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ImportHistoryItem:
    try:
        hist = confirm_csv_import(
            db=db,
            import_id=payload.import_id,
            user_id=current_user.id,
            idempotency_key=payload.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _to_history_item(hist)


@router.get("/history", response_model=list[ImportHistoryItem])
def list_import_history(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[ImportHistoryItem]:
    rows = db.scalars(
        select(ImportHistory)
        .options(joinedload(ImportHistory.uploaded_by), joinedload(ImportHistory.dataset_version))
        .order_by(ImportHistory.id.desc())
        .limit(50)
    ).all()
    return [_to_history_item(r) for r in rows]


@router.get("/template/{import_type}")
def download_import_template(
    import_type: str,
    _user: Annotated[User, Depends(get_current_user)],
) -> Response:
    try:
        csv_text = generate_template_csv(import_type)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{import_type}_template.csv"'},
    )
