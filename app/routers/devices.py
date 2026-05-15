from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas import InventoryItemCreate
from app.services.inventory_service import get_session, scan_inventory_item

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

    payload = InventoryItemCreate(
        device_type=device_type,
        device_role=device_role,
        asset_tag=(asset_tag or "").strip() or None,
        serial_number=(serial_number or "").strip() or None,
        notes=notes,
    )

    comparison = scan_inventory_item(db=db, session_id=session.id, payload=payload)

    return templates.TemplateResponse(
        "comparison.html",
        {
            "request": request,
            **comparison,
        },
    )
