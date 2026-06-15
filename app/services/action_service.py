from datetime import datetime
import ast
import csv
import io
import json
import re

from sqlalchemy.orm import Session

from app.config import get_settings
from app.connectors.interfaces import GoogleAdminConnector, IncidentIQConnector
from app.models import ExpectedInventoryItem, InventoryItem, PendingAction
from app.services.connector_factory import get_google_connector, get_incident_iq_connector
from app.services.inventory_service import (
    _create_audit_log,
    build_expected_inventory_views,
    get_session,
    normalize_text,
)

settings = get_settings()


def list_pending_actions(db: Session, session_id: int) -> list[PendingAction]:
    return (
        db.query(PendingAction)
        .filter(PendingAction.session_id == session_id)
        .order_by(PendingAction.created_at.desc(), PendingAction.id.desc())
        .all()
    )


def list_disposal_actions(db: Session, session_id: int) -> list[PendingAction]:
    return (
        db.query(PendingAction)
        .filter(
            PendingAction.session_id == session_id,
            PendingAction.action_type == "Dispose Asset",
            PendingAction.target_system == "Disposal",
            PendingAction.status.notin_(["Cancelled"]),
        )
        .order_by(PendingAction.created_at.desc(), PendingAction.id.desc())
        .all()
    )


def stage_disposal_action(
    db: Session,
    session_id: int,
    *,
    source_kind: str,
    item_id: int,
    reason: str | None = "End Of Life",
    disposal_method: str | None = "Other",
) -> PendingAction | None:
    """Add an expected or scanned device to the local disposal list.

    Disposal is tracked as a PendingAction so no database migration is required.
    Export is CSV-only in this pass; it does not write to Google Admin or IIQ.
    """
    session = get_session(db, session_id)
    if not session:
        return None

    source_kind = (source_kind or "").strip().lower()
    reason = (reason or "End Of Life").strip()
    disposal_method = (disposal_method or "Other").strip()

    expected_item = None
    inventory_item = None
    if source_kind == "expected":
        expected_item = (
            db.query(ExpectedInventoryItem)
            .filter(ExpectedInventoryItem.id == item_id, ExpectedInventoryItem.session_id == session_id)
            .first()
        )
        if not expected_item:
            return None
        device_type = expected_item.device_type or "Unknown"
        asset_tag = expected_item.asset_tag
        serial_number = expected_item.serial_number
        current_value = expected_item.location or expected_item.org_unit_path or session.expected_location_label
    elif source_kind == "inventory":
        inventory_item = (
            db.query(InventoryItem)
            .filter(InventoryItem.id == item_id, InventoryItem.session_id == session_id)
            .first()
        )
        if not inventory_item:
            return None
        device_type = inventory_item.device_type or "Unknown"
        asset_tag = inventory_item.asset_tag
        serial_number = inventory_item.serial_number
        current_value = f"Scanned in {session.expected_location_label or session.room or session.campus}"
    else:
        return None

    if not asset_tag and not serial_number:
        return None

    notes = f"Disposal method: {disposal_method}. Reason: {reason}. Source: {source_kind}."
    return stage_action(
        db,
        session_id,
        {
            "expected_item_id": expected_item.id if expected_item else None,
            "inventory_item_id": inventory_item.id if inventory_item else None,
            "action_type": "Dispose Asset",
            "target_system": "Disposal",
            "device_type": device_type,
            "asset_tag": asset_tag,
            "serial_number": serial_number,
            "current_value": current_value,
            "proposed_value": reason,
            "notes": notes,
        },
    )


def build_transfer_context_for_device(physical_device: dict, destination_mapping: dict | None) -> dict:
    destination_room = None
    if destination_mapping:
        destination_room = destination_mapping.get("room_label") or destination_mapping.get("room")
    return {
        "asset_tag": physical_device.get("asset_tag"),
        "serial_number": physical_device.get("serial_number"),
        "current_room": physical_device.get("incident_iq_location") or physical_device.get("google_ou_path"),
        "destination_room": destination_room,
        "assigned_user": physical_device.get("assigned_user"),
        "preserve_assignment": True,
    }


def build_recommended_actions_for_session(db: Session, session_id: int) -> list[PendingAction]:
    session = get_session(db, session_id)
    if not session:
        return []

    draft_actions = db.query(PendingAction).filter(
        PendingAction.session_id == session_id,
        PendingAction.status == "Draft",
    ).all()
    for action in draft_actions:
        db.delete(action)
    db.commit()

    expected_views = build_expected_inventory_views(db, session_id)
    created_actions: list[PendingAction] = []

    for physical_device in expected_views["physical_devices"]:
        for action_data in build_actions_for_physical_device(db, session_id, physical_device):
            action = _create_pending_action(db, session_id, action_data, status="Draft", actor=settings.default_actor)
            created_actions.append(action)

    for comparison_row in expected_views["chromebook_comparison"]:
        for action_data in build_actions_for_chromebook_comparison(session_id, comparison_row):
            action = _create_pending_action(db, session_id, action_data, status="Draft", actor=settings.default_actor)
            created_actions.append(action)

    scanned_items = (
        db.query(InventoryItem)
        .filter(InventoryItem.session_id == session_id)
        .order_by(InventoryItem.created_at.desc(), InventoryItem.id.desc())
        .all()
    )
    for item in scanned_items:
        for action_data in _build_actions_for_scanned_item(session, item):
            action = _create_pending_action(db, session_id, action_data, status="Draft", actor=settings.default_actor)
            created_actions.append(action)

    _create_audit_log(
        db=db,
        actor=settings.default_actor,
        action="recommended_actions_generated",
        session=session,
        source_system="Local App",
        result="success",
        details=f"Generated {len(created_actions)} recommended action records.",
    )
    unique_actions: dict[int, PendingAction] = {}
    for action in created_actions:
        unique_actions[action.id] = action
    return list(unique_actions.values())


def build_actions_for_physical_device(db: Session, session_id: int, physical_device: dict) -> list[dict]:
    session = get_session(db, session_id)
    if not session:
        return []

    actions: list[dict] = []
    status = physical_device.get("physical_inventory_status") or ""
    device_type = physical_device.get("device_type") or "Unknown"
    asset_tag = physical_device.get("asset_tag")
    serial_number = physical_device.get("serial_number")
    is_chromebook = normalize_text(device_type) == "chromebook"

    if status == "Review - Missing in Incident IQ":
        known_assigned_user = physical_device.get("google_annotated_user") or physical_device.get("assigned_user")
        create_notes = "Create the missing Incident IQ asset from the Google Admin source record."
        proposed_value = session.incident_iq_location_name
        if known_assigned_user:
            create_notes = f"{create_notes} Assigned user: {known_assigned_user}."
            proposed_value = f"{session.incident_iq_location_name or '-'} | Assigned user: {known_assigned_user}"
        else:
            create_notes = f"{create_notes} Assignment unknown."
            proposed_value = f"{session.incident_iq_location_name or '-'} | Assignment unknown"
        actions.append(
            _action_dict(
                action_type="Create Incident IQ Asset",
                target_system="Incident IQ",
                device_type=device_type,
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value="Asset not present in Incident IQ",
                proposed_value=proposed_value,
                expected_item_id=physical_device.get("matched_expected_item_id"),
                notes=create_notes,
                button_label="Create IIQ Asset",
            )
        )
    elif status == "Review - Missing from Google expected OU" and is_chromebook:
        actions.append(
            _action_dict(
                action_type="Mark Needs Review",
                target_system="Google Admin",
                device_type=device_type,
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=physical_device.get("google_ou_path") or "Missing from Google expected OU",
                proposed_value=session.google_ou_path_api,
                expected_item_id=physical_device.get("matched_expected_item_id"),
                notes="Review Google placement before moving or restoring this Chromebook.",
                button_label="Review Google Room",
            )
        )
    elif status == "Review - Google OU Mismatch":
        preserve_note = ""
        if is_chromebook and physical_device.get("assigned_user"):
            preserve_note = f" Preserve assigned user: {physical_device.get('assigned_user')}."
        actions.append(
            _action_dict(
                action_type="Update Google OU",
                target_system="Google Admin",
                device_type=device_type,
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=physical_device.get("google_ou_path"),
                proposed_value=session.google_ou_path_api,
                expected_item_id=physical_device.get("matched_expected_item_id"),
                notes=f"Move the Google Admin device into the session OU after confirmation.{preserve_note}",
                button_label="Move Google to This Room",
            )
        )
    elif status == "Review - IIQ Location Mismatch":
        preserve_note = ""
        if is_chromebook and physical_device.get("assigned_user"):
            preserve_note = f" Preserve assigned user: {physical_device.get('assigned_user')}."
        actions.append(
            _action_dict(
                action_type="Update Incident IQ Location",
                target_system="Incident IQ",
                device_type=device_type,
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=physical_device.get("incident_iq_location"),
                proposed_value=session.incident_iq_location_name,
                expected_item_id=physical_device.get("matched_expected_item_id"),
                notes=f"Update the Incident IQ asset to the mapped session location.{preserve_note}",
                button_label="Move IIQ to This Room",
            )
        )

    if physical_device.get("scan_state") == "Missing - Expected":
        actions.append(
            _action_dict(
                action_type="Mark Missing",
                target_system="Local App",
                device_type=device_type,
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value="Expected but not scanned",
                proposed_value="Marked missing for follow-up",
                expected_item_id=physical_device.get("matched_expected_item_id"),
                notes="Mark this expected device as missing after reconciliation.",
                button_label="Mark Missing",
            )
        )

    actions.append(
        _action_dict(
            action_type="Mark Needs Review",
            target_system="Local App",
            device_type=device_type,
            asset_tag=asset_tag,
            serial_number=serial_number,
            current_value=status,
            proposed_value="Needs Review",
            expected_item_id=physical_device.get("matched_expected_item_id"),
            notes="Flag this device for manual review.",
            button_label="Flag for Later",
        )
    )
    return _dedupe_action_dicts(actions)


def build_actions_for_chromebook_comparison(session_id: int, comparison_row: dict) -> list[dict]:
    del session_id
    actions: list[dict] = []
    match_status = comparison_row.get("match_status") or "Review"
    assignment_status = comparison_row.get("assignment_match_status") or "Not Assigned / Unknown"
    preserve_note = ""
    if comparison_row.get("iiq_assigned_user") or comparison_row.get("google_annotated_user"):
        preserve_user = comparison_row.get("iiq_assigned_user") or comparison_row.get("google_annotated_user")
        preserve_note = f" Preserve assigned user: {preserve_user}."
    asset_tag = comparison_row.get("google_asset_tag") or comparison_row.get("iiq_asset_tag")
    serial_number = comparison_row.get("google_serial") or comparison_row.get("iiq_serial")

    if match_status == "Missing in Incident IQ":
        assigned_user = comparison_row.get("google_annotated_user")
        proposed_value = comparison_row.get("iiq_location") or "Create at mapped location"
        create_notes = "Create the missing Chromebook asset in Incident IQ."
        if assigned_user:
            proposed_value = f"{proposed_value} | Assigned user: {assigned_user}"
            create_notes = f"{create_notes} Assigned user: {assigned_user}."
        else:
            create_notes = f"{create_notes} Assignment unknown."
        actions.append(
            _action_dict(
                action_type="Create Incident IQ Asset",
                target_system="Incident IQ",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value="Missing in Incident IQ",
                proposed_value=proposed_value,
                notes=create_notes,
                button_label="Create IIQ Asset",
            )
        )
    elif match_status == "Missing from Google Expected OU":
        actions.append(
            _action_dict(
                action_type="Mark Needs Review",
                target_system="Google Admin",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value="Missing from Google expected OU",
                proposed_value=comparison_row.get("google_ou") or "Review OU placement",
                notes="Manual review is required before any Google OU move.",
                button_label="Review Google Room",
            )
        )
    elif match_status == "Asset Tag Mismatch":
        actions.append(
            _action_dict(
                action_type="Mark Needs Review",
                target_system="Both",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=f"Google={comparison_row.get('google_asset_tag') or '-'} | IIQ={comparison_row.get('iiq_asset_tag') or '-'}",
                proposed_value="Identifier review required",
                notes="Do not auto-update identifiers. Review both systems manually.",
                button_label="Review Identifiers",
            )
        )
    elif match_status == "Serial Mismatch":
        actions.append(
            _action_dict(
                action_type="Mark Needs Review",
                target_system="Both",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=f"Google={comparison_row.get('google_serial') or '-'} | IIQ={comparison_row.get('iiq_serial') or '-'}",
                proposed_value="Manual review required",
                notes="Serial mismatch should never auto-stage an update.",
                button_label="Review Only",
            )
        )
    elif match_status == "Google OU Mismatch":
        actions.append(
            _action_dict(
                action_type="Update Google OU",
                target_system="Google Admin",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=comparison_row.get("google_ou"),
                proposed_value="Mapped session OU",
                notes=f"Move the Chromebook into the mapped Google OU after confirmation.{preserve_note}",
                button_label="Move Google to This Room",
            )
        )
        if preserve_note:
            actions.append(
                _action_dict(
                    action_type="Preserve Assigned User During Transfer",
                    target_system="Both",
                    device_type="Chromebook",
                    asset_tag=asset_tag,
                    serial_number=serial_number,
                    current_value=comparison_row.get("iiq_assigned_user") or comparison_row.get("google_annotated_user"),
                    proposed_value="Preserve existing assignment",
                    notes=preserve_note.strip(),
                    button_label="Preserve User",
                )
            )
    elif match_status == "IIQ Location Mismatch":
        actions.append(
            _action_dict(
                action_type="Update Incident IQ Location",
                target_system="Incident IQ",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=comparison_row.get("iiq_location"),
                proposed_value="Mapped session location",
                notes=f"Update Incident IQ after staged confirmation.{preserve_note}",
                button_label="Move IIQ to This Room",
            )
        )
        if preserve_note:
            actions.append(
                _action_dict(
                    action_type="Preserve Assigned User During Transfer",
                    target_system="Both",
                    device_type="Chromebook",
                    asset_tag=asset_tag,
                    serial_number=serial_number,
                    current_value=comparison_row.get("iiq_assigned_user") or comparison_row.get("google_annotated_user"),
                    proposed_value="Preserve existing assignment",
                    notes=preserve_note.strip(),
                    button_label="Preserve User",
                )
            )

    if assignment_status == "Assignment Mismatch":
        actions.append(
            _action_dict(
                action_type="Mark Needs Review",
                target_system="Both",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=f"Google={comparison_row.get('google_annotated_user') or '-'} | IIQ={comparison_row.get('iiq_assigned_user') or '-'}",
                proposed_value="Review assignment mismatch",
                notes="Assignment mismatch exists across systems.",
                button_label="Review User Assignment",
            )
        )
    elif assignment_status == "IIQ Assignment Only":
        actions.append(
            _action_dict(
                action_type="Update Google Annotated User",
                target_system="Google Admin",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=comparison_row.get("google_annotated_user") or "Blank",
                proposed_value=comparison_row.get("iiq_assigned_user"),
                notes="Informational recommendation only. Stage manually if approved.",
                button_label="Copy User to Google",
            )
        )
    elif assignment_status == "Google Assignment Only":
        actions.append(
            _action_dict(
                action_type="Update IIQ Assigned User",
                target_system="Incident IQ",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=comparison_row.get("iiq_assigned_user") or "Blank",
                proposed_value=comparison_row.get("google_annotated_user"),
                notes="Informational recommendation only. Stage manually if approved.",
                button_label="Copy User to IIQ",
            )
        )

    if match_status != "Match":
        actions.append(
            _action_dict(
                action_type="Mark Needs Review",
                target_system="Local App",
                device_type="Chromebook",
                asset_tag=asset_tag,
                serial_number=serial_number,
                current_value=match_status,
                proposed_value="Needs Review",
                notes="Track this Chromebook mismatch for follow-up.",
                button_label="Flag for Later",
            )
        )

    return _dedupe_action_dicts(actions)


def stage_action(db: Session, session_id: int, action_data: dict) -> PendingAction | None:
    session = get_session(db, session_id)
    if not session:
        return None

    actor = action_data.get("actor") or settings.default_actor
    action_id = _to_int(action_data.get("action_id"))
    action: PendingAction | None = None
    if action_id:
        action = db.query(PendingAction).filter(PendingAction.id == action_id, PendingAction.session_id == session_id).first()

    if action:
        if action.status == "Executed Mock":
            return action
        action.status = "Staged"
        action.actor = actor
        action.notes = action_data.get("notes") or action.notes
        action.result_message = None
        db.add(action)
        db.commit()
        db.refresh(action)
    else:
        action = _create_pending_action(db, session_id, action_data, status="Staged", actor=actor)

    _create_audit_log(
        db=db,
        actor=actor,
        action="pending_action_staged",
        session=session,
        source_system=action.target_system,
        result="success",
        details=f"Staged action #{action.id}: {action.action_type}.",
        device_type=action.device_type,
        asset_tag=action.asset_tag,
        serial_number=action.serial_number,
    )
    return action


def cancel_action(db: Session, action_id: int) -> PendingAction | None:
    action = db.query(PendingAction).filter(PendingAction.id == action_id).first()
    if not action:
        return None
    if action.status == "Executed Mock":
        return action

    session = get_session(db, action.session_id)
    action.status = "Cancelled"
    action.result_message = "Action cancelled before execution."
    action.updated_at = datetime.utcnow()
    db.add(action)
    db.commit()
    db.refresh(action)

    if session:
        _create_audit_log(
            db=db,
            actor=action.actor or settings.default_actor,
            action="pending_action_cancelled",
            session=session,
            source_system=action.target_system,
            result="success",
            details=f"Cancelled action #{action.id}: {action.action_type}.",
            device_type=action.device_type,
            asset_tag=action.asset_tag,
            serial_number=action.serial_number,
        )
    return action


def execute_mock_action(db: Session, action_id: int) -> PendingAction | None:
    action = db.query(PendingAction).filter(PendingAction.id == action_id).first()
    if not action:
        return None
    if action.status != "Staged":
        return action

    session = get_session(db, action.session_id)
    google = get_google_connector()
    incident = get_incident_iq_connector()

    try:
        response = _dispatch_mock_action(action, session, google, incident)
        action.status = "Executed Mock" if response.get("success") else "Failed Mock"
        action.result_message = response.get("message") or "Mock action completed."
        action.executed_at = datetime.utcnow()
        db.add(action)
        db.commit()
        db.refresh(action)
    except Exception as exc:
        action.status = "Failed Mock"
        action.result_message = f"Mock action failed: {exc}"
        action.executed_at = datetime.utcnow()
        db.add(action)
        db.commit()
        db.refresh(action)

    if session:
        _create_audit_log(
            db=db,
            actor=action.actor or settings.default_actor,
            action="pending_action_executed_mock",
            session=session,
            source_system=action.target_system,
            result="success" if action.status == "Executed Mock" else "error",
            details=f"Executed action #{action.id}: {action.action_type}. {action.result_message or ''}".strip(),
            device_type=action.device_type,
            asset_tag=action.asset_tag,
            serial_number=action.serial_number,
        )
    return action


def execute_all_mock_actions(db: Session, session_id: int) -> dict:
    staged_actions = (
        db.query(PendingAction)
        .filter(PendingAction.session_id == session_id, PendingAction.status == "Staged")
        .order_by(PendingAction.created_at.asc(), PendingAction.id.asc())
        .all()
    )
    results = []
    for action in staged_actions:
        results.append(execute_mock_action(db, action.id))

    executed = sum(1 for action in results if action and action.status == "Executed Mock")
    failed = sum(1 for action in results if action and action.status == "Failed Mock")
    return {"total": len(staged_actions), "executed": executed, "failed": failed}




def submit_room_inventory(db: Session, session_id: int) -> dict:
    """Finalize the field review step and generate pending changes for export/manual processing."""
    from app.services.inventory_service import run_reconcile_session

    session = get_session(db, session_id)
    if not session:
        return {"success": False, "message": "Session not found", "actions_created": 0}

    summary = run_reconcile_session(db, session_id)
    actions = build_recommended_actions_for_session(db, session_id)
    session.status = "Submitted - Awaiting Updates"
    db.add(session)
    db.commit()
    _create_audit_log(
        db=db,
        actor=settings.default_actor,
        action="session_submit_room_inventory",
        session=session,
        source_system="Local App",
        result="success",
        details=(
            f"Submitted room inventory. Generated {len(actions)} pending action(s). "
            f"Matched {summary.get('present_matched', 0)}, unexpected {summary.get('unexpected', 0)}, "
            f"missing {summary.get('expected_missing', 0)}."
        ),
    )
    return {"success": True, "actions_created": len(actions), "summary": summary}


def export_iiq_bulk_update_csv(db: Session, session_id: int) -> str:
    """Export staged/draft Incident IQ changes using the IIQ bulk asset import template columns."""
    session = get_session(db, session_id)
    if not session:
        return ""
    actions = _exportable_actions(db, session_id, target_system="Incident IQ")
    headers = _iiq_bulk_headers()
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=headers, lineterminator="\n")
    writer.writeheader()
    target_location, target_room = _split_location_room(session.incident_iq_location_name)
    for action in actions:
        context = _lookup_action_export_context(db, session_id, action)
        row = {header: "" for header in headers}

        # Keep identifiers populated whenever we can. IIQ bulk tools usually match on
        # Asset Tag and/or Serial Number, so these should not be left blank if the app
        # has the values from the scan or expected IIQ inventory row.
        row["Asset Tag"] = context.get("asset_tag") or ""
        row["Serial Number"] = context.get("serial_number") or ""

        # These are copied from the current IIQ/scan context so the exported row is
        # useful to review and does not force the technician to retype known fields.
        row["Model Name"] = context.get("model") or ""
        row["Owner"] = context.get("owner") or ""
        row["Asset Status"] = context.get("status") or ""

        if action.action_type in {"Update Incident IQ Location", "Create Incident IQ Asset"}:
            row["Location"] = target_location or session.campus or ""
            row["Room"] = target_room or session.room or ""
        elif context.get("location") or context.get("room"):
            # Non-location IIQ actions still get the current location context for review.
            row["Location"] = context.get("location") or ""
            row["Room"] = context.get("room") or ""

        if action.action_type == "Update Incident IQ Status" and action.proposed_value:
            row["Asset Status"] = action.proposed_value
        if action.action_type == "Update IIQ Assigned User" and action.proposed_value:
            row["Owner"] = action.proposed_value

        row["Notes"] = _build_bulk_note(session, action)
        writer.writerow(row)
    return buffer.getvalue()


def export_pending_actions_csv(db: Session, session_id: int) -> str:
    session = get_session(db, session_id)
    if not session:
        return ""
    actions = _exportable_actions(db, session_id)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([
        "session_id", "campus", "room", "cart", "status", "action_id", "action_type", "target_system",
        "device_type", "asset_tag", "serial_number", "current_value", "proposed_value",
        "action_status", "result_message", "notes", "created_at", "updated_at",
    ])
    for action in actions:
        writer.writerow([
            session.id, session.campus, session.room or "", session.cart or "", session.status,
            action.id, action.action_type, action.target_system, action.device_type or "",
            action.asset_tag or "", action.serial_number or "", action.current_value or "",
            action.proposed_value or "", action.status, action.result_message or "", action.notes or "",
            action.created_at.isoformat() if action.created_at else "",
            action.updated_at.isoformat() if action.updated_at else "",
        ])
    return buffer.getvalue()


def export_google_staged_csv(db: Session, session_id: int) -> str:
    session = get_session(db, session_id)
    if not session:
        return ""
    actions = _exportable_actions(db, session_id, target_system="Google Admin")
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([
        "session_id", "campus", "room", "cart", "action_id", "action_type", "device_type",
        "asset_tag", "serial_number", "current_google_ou", "target_google_ou", "current_value",
        "proposed_value", "assigned_or_recent_user", "status", "notes",
    ])
    for action in actions:
        assigned_user = _extract_assigned_user(action.notes) or ""
        writer.writerow([
            session.id, session.campus, session.room or "", session.cart or "", action.id,
            action.action_type, action.device_type or "", action.asset_tag or "", action.serial_number or "",
            action.current_value or "", action.proposed_value or session.google_ou_path_api or "",
            action.current_value or "", action.proposed_value or "", assigned_user, action.status,
            action.notes or "",
        ])
    return buffer.getvalue()


def export_disposal_csv(db: Session, session_id: int) -> str:
    """Export the disposal list in a format that matches the district disposal form columns.

    The uploaded form uses School, Department, Disposal Method, table columns for
    MESD property tag, property description, serial number, unit price, and a
    business-use-only disposal date. This CSV is designed to be attached to that
    form or pasted into a spreadsheet backing it.
    """
    session = get_session(db, session_id)
    if not session:
        return ""

    actions = list_disposal_actions(db, session_id)
    buffer = io.StringIO()
    headers = [
        "School",
        "Department",
        "Disposal Method",
        "Reason for Disposal",
        "Requestor",
        "Request Date",
        "MESD Property Tag Number",
        "Property Description",
        "Serial Number",
        "Unit Price",
        "Business Use Only: Disposal Date",
        "Session ID",
        "Campus",
        "Room",
        "Cart",
        "Source Notes",
    ]
    writer = csv.DictWriter(buffer, fieldnames=headers, lineterminator="\n")
    writer.writeheader()

    for action in actions:
        context = _lookup_action_export_context(db, session_id, action)
        disposal_method = _extract_note_value(action.notes, "Disposal method") or "Other"
        reason = action.proposed_value or _extract_note_value(action.notes, "Reason") or "End Of Life"
        writer.writerow({
            "School": "Murphy Elementary School District",
            "Department": "IT Department",
            "Disposal Method": disposal_method,
            "Reason for Disposal": reason,
            "Requestor": settings.default_actor,
            "Request Date": datetime.utcnow().strftime("%m/%d/%Y"),
            "MESD Property Tag Number": context.get("asset_tag") or action.asset_tag or "",
            "Property Description": context.get("model") or action.device_type or "",
            "Serial Number": context.get("serial_number") or action.serial_number or "",
            "Unit Price": "",
            "Business Use Only: Disposal Date": "",
            "Session ID": session.id,
            "Campus": session.campus or "",
            "Room": session.room or "",
            "Cart": session.cart or "",
            "Source Notes": action.notes or "",
        })
    return buffer.getvalue()


def export_session_audit_json(db: Session, session_id: int) -> str:
    session = get_session(db, session_id)
    if not session:
        return "{}"
    actions = _exportable_actions(db, session_id)
    payload = {
        "session": {
            "id": session.id,
            "campus": session.campus,
            "school_prefix": session.school_prefix,
            "room": session.room,
            "cart": session.cart,
            "session_type": session.session_type,
            "status": session.status,
            "google_ou_path_display": session.google_ou_path_display,
            "google_ou_path_api": session.google_ou_path_api,
            "incident_iq_location_id": session.incident_iq_location_id,
            "incident_iq_location_name": session.incident_iq_location_name,
            "expected_location_label": session.expected_location_label,
            "created_at": session.created_at.isoformat() if session.created_at else None,
            "updated_at": session.updated_at.isoformat() if session.updated_at else None,
        },
        "pending_actions": [
            {
                "id": action.id,
                "action_type": action.action_type,
                "target_system": action.target_system,
                "device_type": action.device_type,
                "asset_tag": action.asset_tag,
                "serial_number": action.serial_number,
                "current_value": action.current_value,
                "proposed_value": action.proposed_value,
                "status": action.status,
                "result_message": action.result_message,
                "notes": action.notes,
                "created_at": action.created_at.isoformat() if action.created_at else None,
                "updated_at": action.updated_at.isoformat() if action.updated_at else None,
            }
            for action in actions
        ],
    }
    return json.dumps(payload, indent=2, default=str)


def _exportable_actions(db: Session, session_id: int, target_system: str | None = None) -> list[PendingAction]:
    query = db.query(PendingAction).filter(
        PendingAction.session_id == session_id,
        PendingAction.status.notin_(["Cancelled"]),
    )
    if target_system:
        query = query.filter(PendingAction.target_system == target_system)
    return query.order_by(PendingAction.target_system.asc(), PendingAction.action_type.asc(), PendingAction.id.asc()).all()


def _lookup_action_export_context(db: Session, session_id: int, action: PendingAction) -> dict:
    """Collect the best-known export fields for an IIQ bulk-update row.

    PendingAction intentionally stores only a small snapshot. For a useful IIQ bulk
    CSV, enrich the row from the matched scanned item, matched expected IIQ item,
    and raw IIQ summary captured during expected-inventory preload.
    """
    inventory_item = action.inventory_item
    expected_item = action.expected_item

    if inventory_item is None:
        inventory_item = _find_inventory_item_for_action(db, session_id, action)
    if expected_item is None:
        expected_item = _find_expected_item_for_action(db, session_id, action)

    raw = _parse_raw_summary(expected_item.raw_summary if expected_item else None)

    asset_tag = _first_non_empty(
        action.asset_tag,
        getattr(inventory_item, "asset_tag", None),
        getattr(expected_item, "asset_tag", None),
        _raw_value(raw, "asset_tag"),
        _raw_value(raw, "AssetTag"),
    )
    serial_number = _first_non_empty(
        action.serial_number,
        getattr(inventory_item, "serial_number", None),
        getattr(expected_item, "serial_number", None),
        _raw_value(raw, "serial_number"),
        _raw_value(raw, "SerialNumber"),
    )
    owner = _first_non_empty(
        getattr(inventory_item, "assigned_user", None),
        getattr(inventory_item, "assigned_user_email", None),
        getattr(expected_item, "assigned_user", None),
        getattr(expected_item, "assigned_user_email", None),
        _extract_assigned_user(action.proposed_value),
        _extract_assigned_user(action.notes),
        _raw_value(raw, "assigned_user"),
        _raw_value(raw, "assigned_user_email"),
        _raw_value(raw, "google_recent_user_email"),
    )
    status = _first_non_empty(
        getattr(inventory_item, "status", None),
        getattr(expected_item, "status", None),
        _raw_value(raw, "status"),
        _raw_nested_value(raw, "Status", "Name"),
    )
    model = _first_non_empty(
        _raw_value(raw, "model"),
        _raw_value(raw, "name"),
        _raw_value(raw, "Name"),
        _raw_nested_value(raw, "Model", "ModelName"),
        _raw_nested_value(raw, "Model", "Name"),
        getattr(expected_item, "device_type", None),
        getattr(inventory_item, "device_type", None),
    )

    current_location, current_room = _split_location_room(getattr(expected_item, "location", None))
    if not current_location:
        current_location = _raw_value(raw, "location_name") or _raw_nested_value(raw, "Location", "Name")
    if not current_room:
        current_room = _raw_value(raw, "room") or _raw_value(raw, "room_name") or _raw_nested_value(raw, "LocationRoom", "NameFormatted") or _raw_nested_value(raw, "LocationRoom", "Name")

    context = {
        "asset_tag": asset_tag,
        "serial_number": serial_number,
        "owner": owner,
        "status": status,
        "model": model,
        "location": current_location,
        "room": current_room,
    }

    # Unexpected scans often only have InventoryItem.device_type, e.g. "Chromebook",
    # because they were not part of the expected room inventory. For IIQ bulk update
    # exports, that is too generic for the Model Name column. When the context is
    # incomplete, do one read-only IIQ lookup and enrich the CSV row with the real
    # IIQ model/status/serial/location/owner values. This does not write to IIQ.
    return _augment_export_context_from_iiq(context)



def _augment_export_context_from_iiq(context: dict) -> dict:
    """Fill missing/generic export fields with a read-only IIQ asset lookup.

    This is mainly for Present-Unexpected scans. The scanned item may only store
    device_type=Chromebook, but IIQ knows the actual model such as
    "Lenovo 100e Chromebook" or "Lenovo 300e Chromebook".
    """
    asset_tag = context.get("asset_tag")
    serial_number = context.get("serial_number")

    needs_lookup = (
        _is_placeholder_model(context.get("model"))
        or not _clean(context.get("serial_number"))
        or not _clean(context.get("status"))
        or not _clean(context.get("owner"))
        or not _clean(context.get("location"))
        or not _clean(context.get("room"))
    )
    if not needs_lookup or not (asset_tag or serial_number):
        return context

    try:
        incident = get_incident_iq_connector()
        result = incident.search_asset(asset_tag=asset_tag, serial_number=serial_number)
    except Exception:
        return context

    if not result or not result.get("found"):
        return context

    iiq_location, iiq_room = _split_location_room(result.get("location"))
    model = _first_non_empty(
        result.get("model"),
        result.get("name"),
        result.get("asset_name"),
        context.get("model"),
    )

    context["asset_tag"] = _first_non_empty(context.get("asset_tag"), result.get("asset_tag"))
    context["serial_number"] = _first_non_empty(context.get("serial_number"), result.get("serial_number"))
    context["owner"] = _first_non_empty(context.get("owner"), result.get("assigned_user"), result.get("assigned_user_email"), result.get("google_recent_user_email"))
    context["status"] = _first_non_empty(context.get("status"), result.get("status"))
    if not _is_placeholder_model(model):
        context["model"] = model
    context["location"] = _first_non_empty(context.get("location"), result.get("location_name"), iiq_location)
    context["room"] = _first_non_empty(context.get("room"), result.get("room"), iiq_room)
    return context


def _is_placeholder_model(value: str | None) -> bool:
    cleaned = normalize_text(value)
    return cleaned in {"", "unknown", "chromebook", "phone", "smart panel", "projector", "windows pc", "device", "devices"}

def _find_inventory_item_for_action(db: Session, session_id: int, action: PendingAction) -> InventoryItem | None:
    query = db.query(InventoryItem).filter(InventoryItem.session_id == session_id)
    if action.inventory_item_id:
        found = query.filter(InventoryItem.id == action.inventory_item_id).first()
        if found:
            return found
    if action.asset_tag:
        found = query.filter(InventoryItem.asset_tag == action.asset_tag).order_by(InventoryItem.created_at.desc(), InventoryItem.id.desc()).first()
        if found:
            return found
    if action.serial_number:
        found = query.filter(InventoryItem.serial_number == action.serial_number).order_by(InventoryItem.created_at.desc(), InventoryItem.id.desc()).first()
        if found:
            return found
    return None


def _find_expected_item_for_action(db: Session, session_id: int, action: PendingAction) -> ExpectedInventoryItem | None:
    query = db.query(ExpectedInventoryItem).filter(ExpectedInventoryItem.session_id == session_id)
    if action.expected_item_id:
        found = query.filter(ExpectedInventoryItem.id == action.expected_item_id).first()
        if found:
            return found
    if action.asset_tag:
        found = (
            query.filter(ExpectedInventoryItem.asset_tag == action.asset_tag)
            .order_by(ExpectedInventoryItem.source_system.desc(), ExpectedInventoryItem.id.desc())
            .first()
        )
        if found:
            return found
    if action.serial_number:
        found = (
            query.filter(ExpectedInventoryItem.serial_number == action.serial_number)
            .order_by(ExpectedInventoryItem.source_system.desc(), ExpectedInventoryItem.id.desc())
            .first()
        )
        if found:
            return found
    return None


def _parse_raw_summary(value: str | None):
    cleaned = _clean(value)
    if not cleaned:
        return None
    try:
        return ast.literal_eval(cleaned)
    except (SyntaxError, ValueError):
        try:
            return json.loads(cleaned)
        except (TypeError, json.JSONDecodeError):
            return None


def _raw_value(raw, key: str):
    if isinstance(raw, dict):
        value = raw.get(key)
        if isinstance(value, (str, int, float)):
            return str(value)
    return None


def _raw_nested_value(raw, parent_key: str, child_key: str):
    if isinstance(raw, dict) and isinstance(raw.get(parent_key), dict):
        value = raw[parent_key].get(child_key)
        if isinstance(value, (str, int, float)):
            return str(value)
    return None



def _extract_note_value(notes: str | None, label: str) -> str | None:
    cleaned = _clean(notes)
    if not cleaned:
        return None
    pattern = re.compile(rf"{re.escape(label)}\s*:\s*([^.;|]+)", re.IGNORECASE)
    match = pattern.search(cleaned)
    if not match:
        return None
    value = match.group(1).strip()
    return value or None


def _first_non_empty(*values) -> str | None:
    for value in values:
        cleaned = _clean(value)
        if cleaned:
            return cleaned
    return None


def _iiq_bulk_headers() -> list[str]:
    return [
        "Asset Tag", "Serial Number", "Location", "Room", "Specific Location", "Model Name", "Owner",
        "Asset Status", "Funding Source", "Purchased Date", "Purchase Price", "PO Number", "Deployed Date",
        "Warranty Expiration Date", "Warranty Info", "Retired Date", "Notes", "Storage Location",
        "Storage Unit Number", "Storage Slot Number", "Invoice Number", "Vendor", "Insurance Expiration Date",
        "Insurance Info", "Replacement Cost", "Expected Lifetime (years)", "Salvage Value",
    ]


def _split_location_room(label: str | None) -> tuple[str | None, str | None]:
    if not label:
        return None, None
    parts = [part.strip() for part in str(label).split(">") if part.strip()]
    if len(parts) >= 2:
        return parts[0], parts[-1]
    return label.strip(), None


def _build_bulk_note(session, action: PendingAction) -> str:
    pieces = [
        f"Inventory App Session #{session.id}",
        f"Action: {action.action_type}",
    ]
    if action.current_value:
        pieces.append(f"Current: {action.current_value}")
    if action.proposed_value:
        pieces.append(f"Proposed: {action.proposed_value}")
    if action.notes:
        pieces.append(action.notes)
    return " | ".join(pieces)

def _build_actions_for_scanned_item(session, item: InventoryItem) -> list[dict]:
    actions: list[dict] = []
    notes = item.comparison_notes or ""
    if item.reconciliation_status == "Unknown - Review":
        actions.append(
            _action_dict(
                action_type="Create Incident IQ Asset",
                target_system="Incident IQ",
                device_type=item.device_type,
                asset_tag=item.asset_tag,
                serial_number=item.serial_number,
                current_value="Scanned item not found in expected inventory",
                proposed_value=session.incident_iq_location_name,
                inventory_item_id=item.id,
                notes="Unknown scanned item. Create an Incident IQ asset only after staged review.",
                button_label="Create IIQ Asset",
            )
        )
        actions.append(
            _action_dict(
                action_type="Mark Needs Review",
                target_system="Local App",
                device_type=item.device_type,
                asset_tag=item.asset_tag,
                serial_number=item.serial_number,
                current_value=notes or item.reconciliation_status,
                proposed_value="Needs Review",
                inventory_item_id=item.id,
                notes="Flag the unknown scan for manual follow-up.",
                button_label="Flag for Later",
            )
        )
    elif item.reconciliation_status == "Present - Unexpected":
        preserve_note = ""
        if item.assigned_user:
            preserve_note = f" Preserve assigned/recent user: {item.assigned_user}."
        actions.append(
            _action_dict(
                action_type="Update Incident IQ Location",
                target_system="Incident IQ",
                device_type=item.device_type,
                asset_tag=item.asset_tag,
                serial_number=item.serial_number,
                current_value="Asset was scanned in this room but was not expected in this room.",
                proposed_value=session.incident_iq_location_name,
                inventory_item_id=item.id,
                notes=f"Update this asset to the current session room after review.{preserve_note}",
                button_label="Move IIQ to This Room",
            )
        )
        if normalize_text(item.device_type) == "chromebook" and session.google_ou_path_api:
            actions.append(
                _action_dict(
                    action_type="Update Google OU",
                    target_system="Google Admin",
                    device_type=item.device_type,
                    asset_tag=item.asset_tag,
                    serial_number=item.serial_number,
                    current_value="Chromebook scanned outside expected Google/IIQ room inventory.",
                    proposed_value=session.google_ou_path_api,
                    inventory_item_id=item.id,
                    notes="Stage a Google OU move to the current room OU after IIQ/location review.",
                    button_label="Move Google to This Room",
                )
            )
        actions.append(
            _action_dict(
                action_type="Mark Needs Review",
                target_system="Local App",
                device_type=item.device_type,
                asset_tag=item.asset_tag,
                serial_number=item.serial_number,
                current_value=notes or item.reconciliation_status,
                proposed_value="Needs Review",
                inventory_item_id=item.id,
                notes="Unexpected scanned item. Review before accepting location changes.",
                button_label="Flag for Later",
            )
        )
    elif item.reconciliation_status == "Duplicate - Review":
        actions.append(
            _action_dict(
                action_type="Mark Needs Review",
                target_system="Local App",
                device_type=item.device_type,
                asset_tag=item.asset_tag,
                serial_number=item.serial_number,
                current_value=notes or item.reconciliation_status,
                proposed_value="Duplicate scan review",
                inventory_item_id=item.id,
                notes="Duplicate scan detected. Review before accepting any change.",
                button_label="Flag for Later",
            )
        )
        actions.append(
            _action_dict(
                action_type="Ignore / Accept Current State",
                target_system="Local App",
                device_type=item.device_type,
                asset_tag=item.asset_tag,
                serial_number=item.serial_number,
                current_value="Duplicate scan",
                proposed_value="Ignore duplicate",
                inventory_item_id=item.id,
                notes="Ignore the duplicate scan entry after review.",
                button_label="Ignore Duplicate",
            )
        )
    return _dedupe_action_dicts(actions)


def _create_pending_action(db: Session, session_id: int, action_data: dict, status: str, actor: str) -> PendingAction:
    dedupe_query = db.query(PendingAction).filter(
        PendingAction.session_id == session_id,
        PendingAction.action_type == (action_data.get("action_type") or "").strip(),
        PendingAction.target_system == (action_data.get("target_system") or "").strip(),
        PendingAction.asset_tag == _clean(action_data.get("asset_tag")),
        PendingAction.serial_number == _clean(action_data.get("serial_number")),
        PendingAction.status == status,
    )
    existing = dedupe_query.first()
    if existing:
        return existing

    action = PendingAction(
        session_id=session_id,
        inventory_item_id=_to_int(action_data.get("inventory_item_id")),
        expected_item_id=_to_int(action_data.get("expected_item_id")),
        action_type=(action_data.get("action_type") or "").strip(),
        target_system=(action_data.get("target_system") or "Local App").strip(),
        device_type=_clean(action_data.get("device_type")),
        asset_tag=_clean(action_data.get("asset_tag")),
        serial_number=_clean(action_data.get("serial_number")),
        current_value=_clean(action_data.get("current_value")),
        proposed_value=_clean(action_data.get("proposed_value")),
        status=status,
        actor=actor,
        notes=_clean(action_data.get("notes")),
    )
    db.add(action)
    db.commit()
    db.refresh(action)
    return action


def _dispatch_mock_action(action: PendingAction, session, google: GoogleAdminConnector, incident: IncidentIQConnector) -> dict:
    if action.action_type == "Update Google OU":
        return google.move_chromeos_device_to_ou(
            serial_number=action.serial_number,
            org_unit_path=action.proposed_value or (session.google_ou_path_api if session else None),
        )
    if action.action_type in {"Update Google Asset ID", "Update Google Location", "Update Google Notes"}:
        return google.update_chromeos_device_metadata(
            serial_number=action.serial_number,
            annotated_asset_id=action.asset_tag if action.action_type == "Update Google Asset ID" else None,
            annotated_location=action.proposed_value if action.action_type == "Update Google Location" else None,
            notes=action.proposed_value if action.action_type == "Update Google Notes" else action.notes,
        )
    if action.action_type == "Update Google Annotated User":
        return google.update_chromeos_device_metadata(
            serial_number=action.serial_number,
            annotated_user=action.proposed_value,
            notes=action.notes,
        )
    if action.action_type == "Create Incident IQ Asset":
        location_id = session.incident_iq_location_id if session else None
        assigned_user = _extract_assigned_user(action.proposed_value) or _extract_assigned_user(action.notes)
        return incident.create_asset(
            device_type=action.device_type or "Unknown",
            asset_tag=action.asset_tag,
            serial_number=action.serial_number,
            location_id=location_id,
            assigned_user=assigned_user,
            notes=action.notes,
        )
    if action.action_type in {"Update Incident IQ Location", "Update Incident IQ Status", "Update Incident IQ Identifier", "Update IIQ Assigned User"}:
        expected_item = None
        if action.expected_item_id:
            expected_item = db_expected_item(action, session)
        return incident.update_asset(
            asset_id=expected_item.external_id if expected_item else None,
            asset_tag=action.asset_tag,
            serial_number=action.serial_number,
            location_id=(session.incident_iq_location_id if session and action.action_type == "Update Incident IQ Location" else None),
            status=action.proposed_value if action.action_type == "Update Incident IQ Status" else None,
            assigned_user=action.proposed_value if action.action_type == "Update IIQ Assigned User" else _extract_assigned_user(action.proposed_value),
            notes=action.notes,
        )
    return {
        "success": True,
        "mock": True,
        "message": f"Mock local action recorded for {action.action_type}.",
    }


def _extract_assigned_user(value: str | None) -> str | None:
    cleaned = _clean(value)
    if not cleaned:
        return None
    if cleaned.lower().endswith("assignment unknown"):
        return None

    markers = [
        "Assigned user:",
        "Assigned/recent user:",
        "Preserve assigned user:",
        "Preserve assigned/recent user:",
        "Owner:",
    ]
    cleaned_lower = cleaned.lower()
    for marker in markers:
        marker_index = cleaned_lower.find(marker.lower())
        if marker_index >= 0:
            assigned = cleaned[marker_index + len(marker):].split("|", 1)[0].strip().strip(".")
            return assigned or None
    return None


def db_expected_item(action: PendingAction, session) -> ExpectedInventoryItem | None:
    del session
    return action.expected_item


def _action_dict(
    action_type: str,
    target_system: str,
    device_type: str | None,
    asset_tag: str | None,
    serial_number: str | None,
    current_value: str | None,
    proposed_value: str | None,
    notes: str | None,
    button_label: str,
    expected_item_id: int | None = None,
    inventory_item_id: int | None = None,
) -> dict:
    return {
        "action_type": action_type,
        "target_system": target_system,
        "device_type": device_type,
        "asset_tag": asset_tag,
        "serial_number": serial_number,
        "current_value": current_value,
        "proposed_value": proposed_value,
        "notes": notes,
        "button_label": button_label,
        "expected_item_id": expected_item_id,
        "inventory_item_id": inventory_item_id,
    }


def _dedupe_action_dicts(actions: list[dict]) -> list[dict]:
    deduped: list[dict] = []
    seen: set[tuple] = set()
    for action in actions:
        key = (
            action.get("action_type"),
            action.get("target_system"),
            _clean(action.get("asset_tag")),
            _clean(action.get("serial_number")),
            _clean(action.get("current_value")),
            _clean(action.get("proposed_value")),
            _clean(action.get("button_label")),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(action)
    return deduped


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _to_int(value) -> int | None:
    if value in {None, "", "None"}:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

CSV_READY_STATUSES = {"Draft", "Staged", "Needs Review", "Exported", "Executed Mock", "Failed Mock"}
FINAL_ACTION_STATUSES = {"Cancelled", "Applied"}


def _all_csv_ready_actions(db: Session, target_system: str | None = None, include_applied: bool = False) -> list[PendingAction]:
    query = db.query(PendingAction).filter(PendingAction.status.notin_(list({"Cancelled"} if include_applied else FINAL_ACTION_STATUSES)))
    if target_system and target_system != "All":
        query = query.filter(PendingAction.target_system == target_system)
    return query.order_by(PendingAction.target_system.asc(), PendingAction.created_at.asc(), PendingAction.id.asc()).all()


def get_export_center_context(db: Session) -> dict:
    actions = _all_csv_ready_actions(db)
    by_system: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_session: dict[int, dict] = {}
    for action in actions:
        by_system[action.target_system] = by_system.get(action.target_system, 0) + 1
        by_status[action.status] = by_status.get(action.status, 0) + 1
        session = action.session
        if session and session.id not in by_session:
            by_session[session.id] = {
                "id": session.id,
                "campus": session.campus,
                "room": session.room,
                "cart": session.cart,
                "status": session.status,
                "count": 0,
            }
        if session:
            by_session[session.id]["count"] += 1
    return {
        "actions": actions,
        "total": len(actions),
        "by_system": by_system,
        "by_status": by_status,
        "by_session": sorted(by_session.values(), key=lambda row: (row.get("campus") or "", row.get("room") or "", row["id"])),
        "google_count": by_system.get("Google Admin", 0),
        "iiq_count": by_system.get("Incident IQ", 0),
        "disposal_count": by_system.get("Disposal", 0),
        "local_count": by_system.get("Local App", 0),
    }


def mark_csv_actions_status(db: Session, new_status: str, target_system: str | None = None) -> int:
    allowed = {"Exported", "Applied", "Draft", "Staged"}
    if new_status not in allowed:
        return 0
    actions = _all_csv_ready_actions(db, target_system=target_system, include_applied=False)
    updated = 0
    for action in actions:
        if action.status == "Cancelled":
            continue
        action.status = new_status
        action.updated_at = datetime.utcnow()
        if new_status == "Applied":
            action.executed_at = datetime.utcnow()
            action.result_message = "Marked as applied after CSV/manual update."
        elif new_status == "Exported":
            action.result_message = "Marked as exported to CSV."
        db.add(action)
        updated += 1
    db.commit()
    return updated


def export_all_pending_actions_csv(db: Session) -> str:
    actions = _all_csv_ready_actions(db)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([
        "session_id", "campus", "room", "cart", "session_status", "action_id", "action_type", "target_system",
        "device_type", "asset_tag", "serial_number", "current_value", "proposed_value",
        "action_status", "result_message", "notes", "created_at", "updated_at",
    ])
    for action in actions:
        session = action.session
        writer.writerow([
            action.session_id,
            session.campus if session else "",
            session.room if session else "",
            session.cart if session else "",
            session.status if session else "",
            action.id,
            action.action_type,
            action.target_system,
            action.device_type or "",
            action.asset_tag or "",
            action.serial_number or "",
            action.current_value or "",
            action.proposed_value or "",
            action.status,
            action.result_message or "",
            action.notes or "",
            action.created_at.isoformat() if action.created_at else "",
            action.updated_at.isoformat() if action.updated_at else "",
        ])
    return buffer.getvalue()


def export_all_google_staged_csv(db: Session) -> str:
    actions = _all_csv_ready_actions(db, target_system="Google Admin")
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([
        "session_id", "campus", "room", "cart", "action_id", "action_type", "device_type",
        "asset_tag", "serial_number", "current_google_ou", "target_google_ou", "current_value",
        "proposed_value", "assigned_or_recent_user", "status", "notes",
    ])
    for action in actions:
        session = action.session
        assigned_user = _extract_assigned_user(action.notes) or ""
        writer.writerow([
            action.session_id,
            session.campus if session else "",
            session.room if session else "",
            session.cart if session else "",
            action.id,
            action.action_type,
            action.device_type or "",
            action.asset_tag or "",
            action.serial_number or "",
            action.current_value or "",
            action.proposed_value or (session.google_ou_path_api if session else "") or "",
            action.current_value or "",
            action.proposed_value or "",
            assigned_user,
            action.status,
            action.notes or "",
        ])
    return buffer.getvalue()


def export_all_iiq_bulk_update_csv(db: Session) -> str:
    actions = _all_csv_ready_actions(db, target_system="Incident IQ")
    headers = _iiq_bulk_headers()
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=headers, lineterminator="\n")
    writer.writeheader()
    for action in actions:
        session = action.session
        context = _lookup_action_export_context(db, action.session_id, action)
        row = {header: "" for header in headers}
        row["Asset Tag"] = context.get("asset_tag") or ""
        row["Serial Number"] = context.get("serial_number") or ""
        row["Model Name"] = context.get("model") or ""
        row["Owner"] = context.get("owner") or ""
        row["Asset Status"] = context.get("status") or ""
        target_location, target_room = _split_location_room(session.incident_iq_location_name if session else None)
        if action.action_type in {"Update Incident IQ Location", "Create Incident IQ Asset"}:
            row["Location"] = target_location or (session.campus if session else "") or ""
            row["Room"] = target_room or (session.room if session else "") or ""
        elif context.get("location") or context.get("room"):
            row["Location"] = context.get("location") or ""
            row["Room"] = context.get("room") or ""
        if action.action_type == "Update Incident IQ Status" and action.proposed_value:
            row["Asset Status"] = action.proposed_value
        if action.action_type == "Update IIQ Assigned User" and action.proposed_value:
            row["Owner"] = action.proposed_value
        row["Notes"] = _build_bulk_note(session, action) if session else (action.notes or "")
        writer.writerow(row)
    return buffer.getvalue()


def export_all_disposal_csv(db: Session) -> str:
    actions = _all_csv_ready_actions(db, target_system="Disposal")
    buffer = io.StringIO()
    headers = [
        "School",
        "Department",
        "Disposal Method",
        "Reason for Disposal",
        "Requestor",
        "Request Date",
        "MESD Property Tag Number",
        "Property Description",
        "Serial Number",
        "Unit Price",
        "Business Use Only: Disposal Date",
        "Session ID",
        "Campus",
        "Room",
        "Cart",
        "Source Notes",
    ]
    writer = csv.DictWriter(buffer, fieldnames=headers, lineterminator="\n")
    writer.writeheader()
    for action in actions:
        session = action.session
        context = _lookup_action_export_context(db, action.session_id, action)
        disposal_method = _extract_note_value(action.notes, "Disposal method") or "Other"
        reason = action.proposed_value or _extract_note_value(action.notes, "Reason") or "End Of Life"
        writer.writerow({
            "School": "Murphy Elementary School District",
            "Department": "IT Department",
            "Disposal Method": disposal_method,
            "Reason for Disposal": reason,
            "Requestor": settings.default_actor,
            "Request Date": datetime.utcnow().strftime("%m/%d/%Y"),
            "MESD Property Tag Number": context.get("asset_tag") or action.asset_tag or "",
            "Property Description": context.get("model") or action.device_type or "",
            "Serial Number": context.get("serial_number") or action.serial_number or "",
            "Unit Price": "",
            "Business Use Only: Disposal Date": "",
            "Session ID": action.session_id,
            "Campus": session.campus if session else "",
            "Room": session.room if session else "",
            "Cart": session.cart if session else "",
            "Source Notes": action.notes or "",
        })
    return buffer.getvalue()
