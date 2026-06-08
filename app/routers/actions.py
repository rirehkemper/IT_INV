from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.action_service import (
    build_recommended_actions_for_session,
    cancel_action,
    execute_all_mock_actions,
    execute_mock_action,
    list_pending_actions,
    stage_action,
)
from app.services.inventory_service import get_session

router = APIRouter(tags=["actions"])


def _redirect(session_id: int, message: str, msg_type: str = "success") -> RedirectResponse:
    params = urlencode({"msg": message, "msg_type": msg_type})
    return RedirectResponse(url=f"/sessions/{session_id}?{params}#pending-actions", status_code=303)


@router.post("/sessions/{session_id}/actions/generate", response_class=HTMLResponse)
def generate_actions(session_id: int, db: Session = Depends(get_db)):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    actions = build_recommended_actions_for_session(db, session_id)
    return _redirect(session_id, f"Recommended actions generated: {len(actions)} draft action(s).")


@router.post("/sessions/{session_id}/actions/stage", response_class=HTMLResponse)
def stage_single_action(
    session_id: int,
    action_id: int | None = Form(default=None),
    inventory_item_id: int | None = Form(default=None),
    expected_item_id: int | None = Form(default=None),
    action_type: str | None = Form(default=None),
    target_system: str | None = Form(default=None),
    device_type: str | None = Form(default=None),
    asset_tag: str | None = Form(default=None),
    serial_number: str | None = Form(default=None),
    current_value: str | None = Form(default=None),
    proposed_value: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    action = stage_action(
        db,
        session_id,
        {
            "action_id": action_id,
            "inventory_item_id": inventory_item_id,
            "expected_item_id": expected_item_id,
            "action_type": action_type,
            "target_system": target_system,
            "device_type": device_type,
            "asset_tag": asset_tag,
            "serial_number": serial_number,
            "current_value": current_value,
            "proposed_value": proposed_value,
            "notes": notes,
        },
    )
    if not action:
        return _redirect(session_id, "Action could not be staged.", "warning")
    return _redirect(session_id, f"Action staged: {action.action_type}.")


@router.post("/actions/{action_id}/execute-mock", response_class=HTMLResponse)
def execute_single_mock_action(action_id: int, db: Session = Depends(get_db)):
    action = execute_mock_action(db, action_id)
    if not action:
        raise HTTPException(status_code=404, detail="Action not found")

    if action.status == "Executed Mock":
        return _redirect(action.session_id, f"Mock action executed: {action.action_type}.")
    if action.status == "Failed Mock":
        return _redirect(action.session_id, f"Mock action failed: {action.result_message}", "danger")
    return _redirect(action.session_id, f"Action is in status '{action.status}' and was not executed.", "warning")


@router.post("/sessions/{session_id}/actions/execute-all-mock", response_class=HTMLResponse)
def execute_session_mock_actions(session_id: int, db: Session = Depends(get_db)):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    result = execute_all_mock_actions(db, session_id)
    if result["failed"]:
        return _redirect(
            session_id,
            f"Execute All Mock Actions finished: {result['executed']} executed, {result['failed']} failed.",
            "warning",
        )
    return _redirect(session_id, f"Execute All Mock Actions finished: {result['executed']} executed.")


@router.post("/actions/{action_id}/cancel", response_class=HTMLResponse)
def cancel_single_action(action_id: int, db: Session = Depends(get_db)):
    action = cancel_action(db, action_id)
    if not action:
        raise HTTPException(status_code=404, detail="Action not found")
    return _redirect(action.session_id, f"Action cancelled: {action.action_type}.", "warning")


@router.get("/sessions/{session_id}/actions", response_class=HTMLResponse)
def session_actions_page(session_id: int, db: Session = Depends(get_db)):
    session = get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    list_pending_actions(db, session_id)
    return RedirectResponse(url=f"/sessions/{session_id}#pending-actions", status_code=303)