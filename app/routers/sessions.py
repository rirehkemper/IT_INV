from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas import InventorySessionCreate
from app.services.inventory_service import (
    SESSION_TYPES,
    create_session,
    export_session_csv,
    find_location_mapping,
    get_session,
    list_campuses,
    mark_session_complete,
    reconcile_session,
    refresh_expected_inventory,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])

templates = Jinja2Templates(directory="app/templates")


@router.get("/new", response_class=HTMLResponse)
def new_session_page(request: Request, db: Session = Depends(get_db)):
    campuses = list_campuses(db)
    return templates.TemplateResponse(
        "session_new.html",
        {
            "request": request,
            "campuses": campuses,
            "session_types": SESSION_TYPES,
        },
    )


@router.post("", response_class=HTMLResponse)
def create_session_action(
    request: Request,
    campus: str = Form(...),
    school_prefix: str | None = Form(default=None),
    session_type: str = Form(default="Classroom"),
    room: str | None = Form(default=None),
    cart: str | None = Form(default=None),
    assigned_user: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    matches = find_location_mapping(db, campus=campus, session_type=session_type, room=room, cart=cart)

    if len(matches) > 1:
        return templates.TemplateResponse(
            "session_mapping_select.html",
            {
                "request": request,
                "matches": matches,
                "campus": campus,
                "school_prefix": school_prefix,
                "session_type": session_type,
                "room": room,
                "cart": cart,
                "assigned_user": assigned_user,
                "notes": notes,
            },
        )

    payload = InventorySessionCreate(
        campus=campus,
        school_prefix=school_prefix,
        session_type=session_type,
        room=room,
        cart=cart,
        assigned_user=assigned_user,
        location_mapping_id=matches[0].id if len(matches) == 1 else None,
        notes=notes,
    )
    session = create_session(db, payload)
    return RedirectResponse(url=f"/sessions/{session.id}", status_code=303)


@router.post("/select-mapping", response_class=HTMLResponse)
def create_session_with_mapping(
    campus: str = Form(...),
    school_prefix: str | None = Form(default=None),
    session_type: str = Form(default="Classroom"),
    room: str | None = Form(default=None),
    cart: str | None = Form(default=None),
    assigned_user: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    location_mapping_id: int = Form(...),
    db: Session = Depends(get_db),
):
    payload = InventorySessionCreate(
        campus=campus,
        school_prefix=school_prefix,
        session_type=session_type,
        room=room,
        cart=cart,
        assigned_user=assigned_user,
        location_mapping_id=location_mapping_id,
        notes=notes,
    )
    session = create_session(db, payload)
    return RedirectResponse(url=f"/sessions/{session.id}", status_code=303)


@router.get("/{session_id}", response_class=HTMLResponse)
def session_detail_page(session_id: int, request: Request, db: Session = Depends(get_db)):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    device_types = [
        "Chromebook",
        "Windows PC",
        "Laptop",
        "Phone",
        "Smart Panel",
        "Projector",
        "Chromebook Cart",
        "Other",
    ]

    summary = reconcile_session(db, session.id)
    expected_items = [
        item for item in session.expected_items if item.serial_number or item.asset_tag
    ]

    return templates.TemplateResponse(
        "session_detail.html",
        {
            "request": request,
            "session": session,
            "expected_items": expected_items,
            "summary": summary,
            "device_types": device_types,
        },
    )


@router.post("/{session_id}/refresh", response_class=HTMLResponse)
def refresh_session_expected(session_id: int, db: Session = Depends(get_db)):
    refresh_expected_inventory(db, session_id)
    return RedirectResponse(url=f"/sessions/{session_id}", status_code=303)


@router.post("/{session_id}/reconcile", response_class=HTMLResponse)
def reconcile_session_action(session_id: int):
    return RedirectResponse(url=f"/sessions/{session_id}", status_code=303)


@router.get("/{session_id}/export")
def export_session_action(session_id: int, db: Session = Depends(get_db)):
    csv_content = export_session_csv(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_inventory.csv"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.post("/{session_id}/complete", response_class=HTMLResponse)
def complete_session_action(session_id: int, db: Session = Depends(get_db)):
    mark_session_complete(db, session_id)
    return RedirectResponse(url=f"/sessions/{session_id}", status_code=303)
