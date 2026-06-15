from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas import InventoryItemCreate
from app.services.inventory_service import get_session, log_scan_error, scan_inventory_item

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
