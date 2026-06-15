from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas import InventoryItemCreate
from app.services.inventory_service import get_session, log_scan_error, quick_scan_identifier, scan_inventory_item, undo_last_scan

router = APIRouter(prefix="/devices", tags=["devices"])

templates = Jinja2Templates(directory="app/templates")


@router.post("/scan/{session_id}", response_class=HTMLResponse)
def scan_device_action(
    session_id: int,
    request: Request,
    device_type: str | None = Form(default=None),
    device_role: str | None = Form(default=None),
    asset_tag: str | None = Form(default=None),
    serial_number: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if session.status == "Completed":
        params = urlencode({"msg": "Session is completed. Click 'Reopen Session' to add new scans.", "msg_type": "warning"})
        return RedirectResponse(url=f"/sessions/{session_id}?{params}", status_code=303)

    try:
        payload = InventoryItemCreate(
            device_type=device_type,
            device_role=device_role,
            asset_tag=(asset_tag or "").strip() or None,
            serial_number=(serial_number or "").strip() or None,
            notes=notes,
        )

        comparison = scan_inventory_item(db=db, session_id=session.id, payload=payload)
    except ValueError as exc:
        db.rollback()
        log_scan_error(
            db=db,
            session=session,
            message=str(exc),
            device_type=device_type,
            asset_tag=asset_tag,
            serial_number=serial_number,
        )
        params = urlencode({"msg": str(exc), "msg_type": "warning"})
        return RedirectResponse(url=f"/sessions/{session_id}?{params}", status_code=303)
    except SQLAlchemyError as exc:
        db.rollback()
        log_scan_error(
            db=db,
            session=session,
            message=f"Database error while saving scan: {exc}",
            device_type=device_type,
            asset_tag=asset_tag,
            serial_number=serial_number,
        )
        params = urlencode({"msg": "Scan failed due to a database error. Please try again.", "msg_type": "danger"})
        return RedirectResponse(url=f"/sessions/{session_id}?{params}", status_code=303)
    except Exception as exc:
        db.rollback()
        log_scan_error(
            db=db,
            session=session,
            message=f"Unexpected scan error: {exc}",
            device_type=device_type,
            asset_tag=asset_tag,
            serial_number=serial_number,
        )
        params = urlencode({"msg": "Scan failed unexpectedly. Check input values and try again.", "msg_type": "danger"})
        return RedirectResponse(url=f"/sessions/{session_id}?{params}", status_code=303)

    return templates.TemplateResponse(
        "comparison.html",
        {
            "request": request,
            **comparison,
        },
    )


@router.post("/quick-scan/{session_id}", response_class=HTMLResponse)
def quick_scan_device_action(
    session_id: int,
    identifier: str | None = Form(default=None),
    identifier_kind: str | None = Form(default="auto"),
    device_type: str | None = Form(default="Chromebook"),
    notes: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    try:
        result = quick_scan_identifier(
            db=db,
            session_id=session.id,
            identifier=identifier,
            identifier_kind=identifier_kind,
            device_type=device_type,
            notes=notes,
        )
    except SQLAlchemyError as exc:
        db.rollback()
        log_scan_error(
            db=db,
            session=session,
            message=f"Database error while saving quick scan: {exc}",
            device_type=device_type,
            asset_tag=identifier,
            serial_number=identifier,
        )
        params = urlencode({"msg": "Quick scan failed due to a database error. Please try again.", "msg_type": "danger"})
        return RedirectResponse(url=f"/sessions/{session_id}?{params}#quick-scan", status_code=303)
    except Exception as exc:
        db.rollback()
        log_scan_error(
            db=db,
            session=session,
            message=f"Unexpected quick scan error: {exc}",
            device_type=device_type,
            asset_tag=identifier,
            serial_number=identifier,
        )
        params = urlencode({"msg": "Quick scan failed unexpectedly. Check the value and try again.", "msg_type": "danger"})
        return RedirectResponse(url=f"/sessions/{session_id}?{params}#quick-scan", status_code=303)

    msg_type = "success" if result.get("success") and result.get("matched_expected") else "info"
    if not result.get("success"):
        msg_type = "warning"
    elif result.get("status") in {"Unknown - Review", "Duplicate - Review", "Present - Unexpected"}:
        msg_type = "warning"

    params = urlencode({"msg": result.get("message") or "Quick scan saved.", "msg_type": msg_type})
    anchor = "#room-checklist" if result.get("matched_expected") else "#quick-scan"
    return RedirectResponse(url=f"/sessions/{session_id}?{params}{anchor}", status_code=303)

@router.post("/undo-last-scan/{session_id}", response_class=HTMLResponse)
def undo_last_scan_action(
    session_id: int,
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    result = undo_last_scan(db=db, session_id=session.id)
    msg_type = "success" if result.get("success") else "warning"
    params = urlencode({"msg": result.get("message") or "Undo request finished.", "msg_type": msg_type})
    return RedirectResponse(url=f"/sessions/{session_id}?{params}#quick-scan", status_code=303)

