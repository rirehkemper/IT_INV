from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import ExpectedInventoryItem
from app.schemas import InventorySessionCreate
from app.services.action_service import (
    build_actions_for_chromebook_comparison,
    build_actions_for_physical_device,
    export_google_staged_csv,
    export_iiq_bulk_update_csv,
    export_disposal_csv,
    export_pending_actions_csv,
    export_session_audit_json,
    list_disposal_actions,
    list_pending_actions,
    stage_action,
    stage_disposal_action,
    submit_room_inventory,
)
from app.services.inventory_service import (
    SESSION_TYPES,
    assign_mapping_to_session,
    build_expected_inventory_views,
    count_expected_physical_devices,
    create_session,
    delete_session,
    export_expected_csv,
    export_reconciliation_csv,
    export_session_csv,
    find_location_mapping,
    find_scanned_item_for_expected,
    get_last_scanned_item,
    get_session,
    list_campuses,
    mark_session_complete,
    reconcile_session,
    refresh_expected_inventory,
    reopen_session,
    run_reconcile_session,
    verify_expected_item_present,
    verify_expected_items_present,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])


def _redirect(url: str, msg: str, msg_type: str = "success", anchor: str = "") -> RedirectResponse:
    params = urlencode({"msg": msg, "msg_type": msg_type})
    return RedirectResponse(url=f"{url}?{params}{anchor}", status_code=303)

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
    if session.status == "Open" and count_expected_physical_devices(db, session.id) == 0:
        return templates.TemplateResponse(
            "session_empty_confirm.html",
            {
                "request": request,
                "session": session,
                "message": "No expected inventory was found for this room. You can continue with an empty audit session or cancel/delete it now.",
            },
        )

    if session.status == "Open":
        msg = "Session created. Expected inventory preloaded."
    else:
        msg = "Session created as Unmapped - Review. No mapping found; expected inventory not preloaded."
    return _redirect(f"/sessions/{session.id}", msg)


@router.post("/select-mapping", response_class=HTMLResponse)
def create_session_with_mapping(
    request: Request,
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
    if session.status == "Open" and count_expected_physical_devices(db, session.id) == 0:
        return templates.TemplateResponse(
            "session_empty_confirm.html",
            {
                "request": request,
                "session": session,
                "message": "No expected inventory was found for this room. You can continue with an empty audit session or cancel/delete it now.",
            },
        )
    return _redirect(f"/sessions/{session.id}", "Session created. Expected inventory preloaded.")


@router.get("/{session_id}", response_class=HTMLResponse)
def session_detail_page(session_id: int, request: Request, db: Session = Depends(get_db)):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    device_types = [
        "Unknown",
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
    expected_views = build_expected_inventory_views(db, session.id)
    physical_devices = []
    for item in expected_views["physical_devices"]:
        row = dict(item)
        row["available_actions"] = build_actions_for_physical_device(db, session.id, row)
        physical_devices.append(row)

    chromebook_comparison = []
    for item in expected_views["chromebook_comparison"]:
        row = dict(item)
        row["available_actions"] = build_actions_for_chromebook_comparison(session.id, row)
        chromebook_comparison.append(row)

    expected_items = [
        item for item in expected_views["raw_records"] if item.serial_number or item.asset_tag
    ]
    has_duplicates = any(item.reconciliation_status == "Duplicate - Review" for item in session.items)
    pending_actions = list_pending_actions(db, session.id)
    disposal_actions = list_disposal_actions(db, session.id)
    last_scanned_item = get_last_scanned_item(db, session.id)

    return templates.TemplateResponse(
        "session_detail.html",
        {
            "request": request,
            "session": session,
            "expected_items": expected_items,
            "summary": summary,
            "device_types": device_types,
            "has_duplicates": has_duplicates,
            "physical_devices": physical_devices,
            "chromebook_comparison": chromebook_comparison,
            "pending_actions": pending_actions,
            "disposal_actions": disposal_actions,
            "last_scanned_item": last_scanned_item,
            "raw_records": expected_views["raw_records"],
        },
    )


@router.post("/{session_id}/refresh", response_class=HTMLResponse)
def refresh_session_expected(session_id: int, db: Session = Depends(get_db)):
    result = refresh_expected_inventory(db, session_id)
    msg = (
        f"Expected inventory refreshed: {result['google_count']} from Google Admin, "
        f"{result['iiq_count']} from Incident IQ ({result['total']} total)."
    )
    return _redirect(f"/sessions/{session_id}", msg)


@router.post("/{session_id}/reconcile", response_class=HTMLResponse)
def reconcile_session_action(session_id: int, db: Session = Depends(get_db)):
    run_reconcile_session(db, session_id)
    return _redirect(f"/sessions/{session_id}", "Session reconciled. Status set to Reconciled.")


@router.post("/{session_id}/submit", response_class=HTMLResponse)
def submit_session_action(session_id: int, db: Session = Depends(get_db)):
    result = submit_room_inventory(db, session_id)
    if not result.get("success"):
        return _redirect(f"/sessions/{session_id}", result.get("message") or "Room submission failed.", "danger")
    return _redirect(
        f"/sessions/{session_id}",
        f"Room submitted. Generated {result.get('actions_created', 0)} pending action(s) for review/export.",
        "success",
    )


@router.post("/{session_id}/audit/verify-expected", response_class=HTMLResponse)
def verify_expected_device_action(
    session_id: int,
    expected_item_id: int = Form(...),
    db: Session = Depends(get_db),
):
    result = verify_expected_item_present(db, session_id=session_id, expected_item_id=expected_item_id)
    if not result.get("success"):
        return _redirect(f"/sessions/{session_id}", result.get("message") or "Device could not be marked found.", "warning", "#room-checklist")
    return _redirect(f"/sessions/{session_id}", result.get("message") or "Device marked found.", "success", "#room-checklist")


@router.post("/{session_id}/audit/verify-selected", response_class=HTMLResponse)
def verify_selected_expected_devices_action(
    session_id: int,
    expected_item_ids: list[int] = Form(default=[]),
    db: Session = Depends(get_db),
):
    if not expected_item_ids:
        return _redirect(f"/sessions/{session_id}", "No devices were selected.", "warning", "#room-checklist")

    result = verify_expected_items_present(db, session_id=session_id, expected_item_ids=expected_item_ids)
    if result.get("failed"):
        return _redirect(
            f"/sessions/{session_id}",
            f"Marked {result.get('created', 0)} found; {result.get('already_found', 0)} were already found; {result.get('failed', 0)} failed. {result.get('message') or ''}".strip(),
            "warning",
            "#room-checklist",
        )
    return _redirect(
        f"/sessions/{session_id}",
        f"Marked {result.get('created', 0)} device(s) found. {result.get('already_found', 0)} were already found.",
        "success",
        "#room-checklist",
    )


@router.post("/{session_id}/continue-empty", response_class=HTMLResponse)
def continue_empty_session_action(session_id: int, db: Session = Depends(get_db)):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return _redirect(
        f"/sessions/{session_id}",
        "Continuing with an empty room session. Use Quick Scan to add devices found in the room.",
        "info",
        "#quick-scan",
    )


@router.post("/{session_id}/delete", response_class=HTMLResponse)
def delete_session_action(
    session_id: int,
    confirm_delete: str = Form(default=""),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if not session:
        return _redirect("/dashboard", "Session was already gone.", "warning")

    if confirm_delete != "DELETE":
        return _redirect(
            f"/sessions/{session_id}",
            "Session was not deleted. Type/submit DELETE confirmation to remove it.",
            "warning",
        )

    label = f"Session #{session.id} - {session.campus}"
    if session.room:
        label += f" {session.room}"
    deleted = delete_session(db, session_id, reason="User deleted incomplete/unneeded inventory session.")
    if not deleted:
        return _redirect("/dashboard", "Session could not be deleted.", "danger")
    return _redirect("/dashboard", f"Deleted {label}.", "warning")



def _get_expected_for_audit_action(db: Session, session_id: int, expected_item_id: int) -> ExpectedInventoryItem | None:
    return (
        db.query(ExpectedInventoryItem)
        .filter(ExpectedInventoryItem.id == expected_item_id, ExpectedInventoryItem.session_id == session_id)
        .first()
    )


@router.post("/{session_id}/audit/mark-missing", response_class=HTMLResponse)
def mark_expected_device_missing_action(
    session_id: int,
    expected_item_id: int = Form(...),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    expected = _get_expected_for_audit_action(db, session_id, expected_item_id)
    if not expected:
        return _redirect(f"/sessions/{session_id}", "Expected device not found.", "warning", "#room-checklist")

    existing = find_scanned_item_for_expected(db, session_id, expected)
    if existing:
        return _redirect(
            f"/sessions/{session_id}",
            "That device is already marked found in this room. No missing item was created.",
            "warning",
            "#room-checklist",
        )

    action = stage_action(
        db,
        session_id,
        {
            "expected_item_id": expected.id,
            "action_type": "Mark Missing",
            "target_system": "Local App",
            "device_type": expected.device_type or "Unknown",
            "asset_tag": expected.asset_tag,
            "serial_number": expected.serial_number,
            "current_value": "Expected in this room but not physically found during room audit.",
            "proposed_value": f"Missing from {session.expected_location_label or session.room or 'current room'}",
            "notes": "Field audit marked this expected device as missing. Review before final export/update.",
        },
    )
    if not action:
        return _redirect(f"/sessions/{session_id}", "Missing action could not be staged.", "warning", "#room-checklist")
    return _redirect(f"/sessions/{session_id}", "Device marked missing for follow-up.", "success", "#pending-actions")


@router.post("/{session_id}/audit/flag-review", response_class=HTMLResponse)
def flag_expected_device_review_action(
    session_id: int,
    expected_item_id: int = Form(...),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    expected = _get_expected_for_audit_action(db, session_id, expected_item_id)
    if not expected:
        return _redirect(f"/sessions/{session_id}", "Expected device not found.", "warning", "#room-checklist")

    action = stage_action(
        db,
        session_id,
        {
            "expected_item_id": expected.id,
            "action_type": "Mark Needs Review",
            "target_system": "Local App",
            "device_type": expected.device_type or "Unknown",
            "asset_tag": expected.asset_tag,
            "serial_number": expected.serial_number,
            "current_value": "Room audit item needs manual review.",
            "proposed_value": "Review later",
            "notes": "Field audit flagged this device for later review.",
        },
    )
    if not action:
        return _redirect(f"/sessions/{session_id}", "Review action could not be staged.", "warning", "#room-checklist")
    return _redirect(f"/sessions/{session_id}", "Device flagged for later review.", "success", "#pending-actions")


@router.post("/{session_id}/disposal/add-expected", response_class=HTMLResponse)
def add_expected_device_to_disposal_action(
    session_id: int,
    expected_item_id: int = Form(...),
    reason: str | None = Form(default="End Of Life"),
    disposal_method: str | None = Form(default="Other"),
    db: Session = Depends(get_db),
):
    action = stage_disposal_action(
        db,
        session_id,
        source_kind="expected",
        item_id=expected_item_id,
        reason=reason,
        disposal_method=disposal_method,
    )
    if not action:
        return _redirect(f"/sessions/{session_id}", "Device could not be added to the disposal list.", "warning", "#room-checklist")
    return _redirect(f"/sessions/{session_id}", "Device added to disposal list.", "success", "#disposal-list")


@router.post("/{session_id}/disposal/add-scanned", response_class=HTMLResponse)
def add_scanned_device_to_disposal_action(
    session_id: int,
    inventory_item_id: int = Form(...),
    reason: str | None = Form(default="End Of Life"),
    disposal_method: str | None = Form(default="Other"),
    db: Session = Depends(get_db),
):
    action = stage_disposal_action(
        db,
        session_id,
        source_kind="inventory",
        item_id=inventory_item_id,
        reason=reason,
        disposal_method=disposal_method,
    )
    if not action:
        return _redirect(f"/sessions/{session_id}", "Scanned device could not be added to the disposal list.", "warning", "#scannedCollapse")
    return _redirect(f"/sessions/{session_id}", "Scanned device added to disposal list.", "success", "#disposal-list")



@router.get("/{session_id}/export")
def export_session_action(session_id: int, db: Session = Depends(get_db)):
    csv_content = export_session_csv(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_scanned.csv"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/{session_id}/export/scanned")
def export_scanned_action(session_id: int, db: Session = Depends(get_db)):
    csv_content = export_session_csv(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_scanned.csv"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/{session_id}/export/expected")
def export_expected_action(session_id: int, db: Session = Depends(get_db)):
    csv_content = export_expected_csv(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_expected.csv"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/{session_id}/export/reconciliation")
def export_reconciliation_action(session_id: int, db: Session = Depends(get_db)):
    csv_content = export_reconciliation_csv(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_reconciliation.csv"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/{session_id}/export/iiq-bulk")
def export_iiq_bulk_action(session_id: int, db: Session = Depends(get_db)):
    csv_content = export_iiq_bulk_update_csv(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_iiq_bulk_asset_updates.csv"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/{session_id}/export/google-staged")
def export_google_staged_action(session_id: int, db: Session = Depends(get_db)):
    csv_content = export_google_staged_csv(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_google_ou_staged_changes.csv"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/{session_id}/export/pending-actions")
def export_pending_actions_action(session_id: int, db: Session = Depends(get_db)):
    csv_content = export_pending_actions_csv(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_pending_actions.csv"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/{session_id}/export/disposal")
def export_disposal_action(session_id: int, db: Session = Depends(get_db)):
    csv_content = export_disposal_csv(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_disposal_list.csv"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/{session_id}/export/audit-json")
def export_audit_json_action(session_id: int, db: Session = Depends(get_db)):
    json_content = export_session_audit_json(db, session_id)
    headers = {"Content-Disposition": f'attachment; filename="session_{session_id}_audit_package.json"'}
    return Response(content=json_content, media_type="application/json", headers=headers)


@router.post("/{session_id}/complete", response_class=HTMLResponse)
def complete_session_action(session_id: int, db: Session = Depends(get_db)):
    mark_session_complete(db, session_id)
    return _redirect(f"/sessions/{session_id}", "Session marked as Completed.")


@router.post("/{session_id}/reopen", response_class=HTMLResponse)
def reopen_session_action(session_id: int, db: Session = Depends(get_db)):
    reopen_session(db, session_id)
    return _redirect(f"/sessions/{session_id}", "Session reopened. You may now add new scans.", "info")


@router.get("/{session_id}/report", response_class=HTMLResponse)
def session_report_page(session_id: int, request: Request, db: Session = Depends(get_db)):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    summary = reconcile_session(db, session.id)
    expected_views = build_expected_inventory_views(db, session.id)
    expected_items = [
        item for item in session.expected_items if item.serial_number or item.asset_tag
    ]
    missing_items = [
        item for item in expected_items
        if summary["expected_states"].get(item.id) == "Missing - Expected"
    ]
    unexpected_items = [
        item for item in session.items
        if item.reconciliation_status == "Present - Unexpected"
    ]
    mismatch_items = [
        item for item in session.items
        if item.reconciliation_status == "Mismatch - Review"
    ]
    duplicate_items = [
        item for item in session.items
        if item.reconciliation_status == "Duplicate - Review"
    ]

    return templates.TemplateResponse(
        "session_report.html",
        {
            "request": request,
            "session": session,
            "summary": summary,
            "physical_devices": expected_views["physical_devices"],
            "chromebook_comparison": expected_views["chromebook_comparison"],
            "expected_items": expected_items,
            "missing_items": missing_items,
            "unexpected_items": unexpected_items,
            "mismatch_items": mismatch_items,
            "duplicate_items": duplicate_items,
        },
    )


@router.get("/{session_id}/find-mapping", response_class=HTMLResponse)
def find_or_assign_mapping_action(session_id: int, db: Session = Depends(get_db)):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    matches = find_location_mapping(
        db,
        campus=session.campus,
        session_type=session.session_type,
        room=session.room,
        cart=session.cart,
    )

    if len(matches) == 1:
        result = assign_mapping_to_session(db, session_id=session.id, mapping_id=matches[0].id)
        preload = result.get("preload", {"google_count": 0, "iiq_count": 0, "total": 0})
        msg = (
            f"Mapping assigned to this session. Preloaded {preload['google_count']} Google and "
            f"{preload['iiq_count']} Incident IQ items ({preload['total']} total)."
        )
        return _redirect(f"/sessions/{session.id}", msg)

    if len(matches) > 1:
        return _redirect(
            "/mappings",
            "Multiple mappings matched this session. Refine or choose the correct mapping in Mappings.",
            "warning",
        )

    return _redirect(
        "/mappings/new",
        "No mapping found for this session. Create a LocationMapping, then refresh this session.",
        "warning",
    )
