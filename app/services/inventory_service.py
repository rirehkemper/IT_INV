import csv
import io

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.config import get_settings
from app.connectors.google_admin import MockGoogleAdminConnector
from app.connectors.incident_iq import MockIncidentIQConnector
from app.models import AuditLog, ExpectedInventoryItem, InventoryItem, InventorySession, LocationMapping
from app.schemas import InventoryItemCreate, InventorySessionCreate
from app.services.recommendation_service import compare_scanned_to_expected, build_recommendation

settings = get_settings()

SESSION_TYPES = ["Classroom", "Cart", "Storage", "Repair", "Audit"]
MAPPING_TYPES = ["Room OU", "Cart OU", "Storage OU", "Repair OU", "Holding Pattern OU"]
REVIEW_STATUSES = {"Mismatch - Review", "Duplicate - Review", "Unknown - Review"}


def list_campuses(db: Session) -> list[str]:
    rows = db.query(LocationMapping.campus).filter(LocationMapping.is_active.is_(True)).distinct().all()
    return sorted([row[0] for row in rows])


def list_sessions(db: Session, limit: int = 20) -> list[InventorySession]:
    return db.query(InventorySession).order_by(InventorySession.created_at.desc()).limit(limit).all()


def get_session(db: Session, session_id: int) -> InventorySession | None:
    return db.query(InventorySession).filter(InventorySession.id == session_id).first()


def list_audit_logs(db: Session, limit: int = 100) -> list[AuditLog]:
    return db.query(AuditLog).order_by(AuditLog.timestamp.desc()).limit(limit).all()


def find_location_mapping(
    db: Session,
    campus: str,
    session_type: str,
    room: str | None,
    cart: str | None,
) -> list[LocationMapping]:
    query = db.query(LocationMapping).filter(
        LocationMapping.is_active.is_(True),
        func.lower(LocationMapping.campus) == (campus or "").strip().lower(),
    )

    if session_type == "Classroom":
        query = query.filter(LocationMapping.mapping_type == "Room OU")
        if room:
            query = query.filter(func.lower(LocationMapping.room) == room.strip().lower())
    elif session_type == "Cart":
        query = query.filter(LocationMapping.mapping_type == "Cart OU")
        if room:
            query = query.filter(func.lower(LocationMapping.room) == room.strip().lower())
        if cart:
            query = query.filter(
                or_(
                    func.lower(LocationMapping.cart) == cart.strip().lower(),
                    func.lower(LocationMapping.cart_label) == cart.strip().lower(),
                )
            )
    elif session_type == "Storage":
        query = query.filter(LocationMapping.mapping_type == "Storage OU")
    elif session_type == "Repair":
        query = query.filter(LocationMapping.mapping_type == "Repair OU")
    else:
        query = query.filter(LocationMapping.mapping_type.in_(["Holding Pattern OU", "Storage OU", "Repair OU"]))

    return query.order_by(LocationMapping.room_label.asc()).all()


def create_session(db: Session, payload: InventorySessionCreate) -> InventorySession:
    mapping = None
    if payload.location_mapping_id:
        mapping = db.query(LocationMapping).filter(LocationMapping.id == payload.location_mapping_id).first()

    status = "active" if mapping else "Unmapped - Review"
    session = InventorySession(
        campus=payload.campus,
        school_prefix=payload.school_prefix,
        room=payload.room,
        cart=payload.cart,
        assigned_user=payload.assigned_user,
        session_type=payload.session_type,
        notes=payload.notes,
        status=status,
        location_mapping_id=mapping.id if mapping else None,
        google_ou_path_display=mapping.google_ou_path_display if mapping else None,
        google_ou_path_api=mapping.google_ou_path_api if mapping else None,
        incident_iq_location_id=mapping.incident_iq_location_id if mapping else None,
        incident_iq_location_name=mapping.incident_iq_location_name if mapping else None,
        expected_location_label=mapping.expected_location_label if mapping else None,
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    if mapping:
        preload_expected_inventory(db, session.id)
    else:
        _create_audit_log(
            db=db,
            actor=settings.default_actor,
            action="mapping_not_found",
            session=session,
            source_system="Local Mapping",
            result="warning",
            details="No mapping found at session creation; preloading skipped.",
        )
    return session


def preload_expected_inventory(db: Session, session_id: int) -> list[ExpectedInventoryItem]:
    session = get_session(db, session_id)
    if not session:
        return []

    db.query(ExpectedInventoryItem).filter(ExpectedInventoryItem.session_id == session_id).delete()
    db.commit()

    created: list[ExpectedInventoryItem] = []

    local_row = ExpectedInventoryItem(
        session_id=session.id,
        source_system="Local Mapping",
        device_type=None,
        device_role=None,
        asset_tag=None,
        serial_number=None,
        external_id=str(session.location_mapping_id) if session.location_mapping_id else None,
        location=session.expected_location_label,
        assigned_user=None,
        status="Mapped" if session.location_mapping_id else "Unmapped",
        org_unit_path=session.google_ou_path_api,
        raw_summary=f"Session mapped to {session.expected_location_label or 'Unmapped'}",
    )
    db.add(local_row)
    created.append(local_row)

    google_connector = MockGoogleAdminConnector()
    if session.google_ou_path_api:
        google_devices = google_connector.list_chromeos_devices_by_ou(session.google_ou_path_api)
        for device in google_devices:
            row = ExpectedInventoryItem(
                session_id=session.id,
                source_system="Google Admin",
                device_type="Chromebook",
                device_role=None,
                asset_tag=device.get("annotated_asset_id"),
                serial_number=device.get("serial_number"),
                external_id=device.get("device_id"),
                location=device.get("annotated_location"),
                assigned_user=device.get("annotated_user"),
                status=device.get("status"),
                org_unit_path=device.get("org_unit_path"),
                raw_summary=str(device),
            )
            db.add(row)
            created.append(row)

    incident_connector = MockIncidentIQConnector()
    if session.incident_iq_location_id:
        iiq_assets = incident_connector.list_assets_by_location(session.incident_iq_location_id)
        for asset in iiq_assets:
            row = ExpectedInventoryItem(
                session_id=session.id,
                source_system="Incident IQ",
                device_type=asset.get("device_type"),
                device_role=None,
                asset_tag=asset.get("asset_tag"),
                serial_number=asset.get("serial_number"),
                external_id=asset.get("asset_id"),
                location=asset.get("location"),
                assigned_user=asset.get("assigned_user"),
                status=asset.get("status"),
                org_unit_path=None,
                raw_summary=str(asset),
            )
            db.add(row)
            created.append(row)

    db.commit()
    _create_audit_log(
        db=db,
        actor=settings.default_actor,
        action="expected_inventory_preload",
        session=session,
        source_system="System",
        result="success",
        details=f"Loaded {len(created)} expected records.",
    )
    return created


def refresh_expected_inventory(db: Session, session_id: int) -> list[ExpectedInventoryItem]:
    return preload_expected_inventory(db, session_id)


def scan_inventory_item(db: Session, session_id: int, payload: InventoryItemCreate) -> dict:
    session = get_session(db, session_id)
    if not session:
        raise ValueError("Session not found")

    scanned = {
        "device_type": (payload.device_type or "").strip() or None,
        "device_role": payload.device_role,
        "asset_tag": (payload.asset_tag or "").strip() or None,
        "serial_number": (payload.serial_number or "").strip() or None,
        "campus": session.campus,
        "room": session.room,
        "cart": session.cart,
        "notes": payload.notes,
    }

    duplicate = _detect_duplicate_scan(db, session_id=session.id, asset_tag=scanned["asset_tag"], serial_number=scanned["serial_number"])
    expected_rows = (
        db.query(ExpectedInventoryItem)
        .filter(
            ExpectedInventoryItem.session_id == session.id,
            or_(ExpectedInventoryItem.asset_tag.is_not(None), ExpectedInventoryItem.serial_number.is_not(None)),
        )
        .all()
    )
    expected_result = compare_scanned_to_expected(scanned, [
        {
            "id": row.id,
            "source_system": row.source_system,
            "asset_tag": row.asset_tag,
            "serial_number": row.serial_number,
        }
        for row in expected_rows
    ])

    google_result = None
    incident_result = None

    reconciliation_status = expected_result.get("status")
    matched_expected = expected_result.get("matched_expected")
    comparison_notes = expected_result.get("notes")

    if duplicate:
        reconciliation_status = "Duplicate - Review"
        comparison_notes = "Duplicate scan detected by asset tag or serial number."
    elif not reconciliation_status:
        google_connector = MockGoogleAdminConnector()
        incident_connector = MockIncidentIQConnector()

        should_lookup_google = scanned["device_type"] is None or scanned["device_type"].lower() in {"chromebook", "unknown"}
        if should_lookup_google:
            google_result = google_connector.search_chromeos_device(
                asset_tag=scanned["asset_tag"],
                serial_number=scanned["serial_number"],
            )
            _create_audit_log(
                db=db,
                actor=settings.default_actor,
                action="fallback_search",
                session=session,
                device_type=scanned["device_type"],
                asset_tag=scanned["asset_tag"],
                serial_number=scanned["serial_number"],
                source_system="Google Admin",
                result="found" if google_result.get("found") else "not_found",
                details=str(google_result),
            )

        incident_result = incident_connector.search_asset(
            asset_tag=scanned["asset_tag"],
            serial_number=scanned["serial_number"],
        )
        _create_audit_log(
            db=db,
            actor=settings.default_actor,
            action="fallback_search",
            session=session,
            device_type=scanned["device_type"],
            asset_tag=scanned["asset_tag"],
            serial_number=scanned["serial_number"],
            source_system="Incident IQ",
            result="found" if incident_result.get("found") else "not_found",
            details=str(incident_result),
        )

        if (google_result and google_result.get("found")) or (incident_result and incident_result.get("found")):
            reconciliation_status = "Present - Unexpected"
            comparison_notes = "Asset found via fallback search but not in expected inventory for this location."
        else:
            reconciliation_status = "Unknown - Review"
            comparison_notes = "Asset not found in expected inventory or fallback lookup."

    item = InventoryItem(
        session_id=session.id,
        device_type=scanned["device_type"],
        device_role=scanned["device_role"],
        asset_tag=scanned["asset_tag"],
        serial_number=scanned["serial_number"],
        campus=session.campus,
        room=session.room,
        cart=session.cart,
        assigned_user=session.assigned_user,
        status="Scanned",
        notes=scanned["notes"],
        reconciliation_status=reconciliation_status or "Unknown - Review",
        matched_expected_item_id=matched_expected.get("id") if matched_expected else None,
        matched_source_system=matched_expected.get("source_system") if matched_expected else None,
        comparison_notes=comparison_notes,
    )
    db.add(item)
    db.commit()
    db.refresh(item)

    recommendation = build_recommendation(
        scanned=scanned,
        expected_result={
            "status": item.reconciliation_status,
            "matched_expected": matched_expected,
        },
        google_result=google_result,
        incident_result=incident_result,
    )

    return {
        "session": session,
        "item": item,
        "scanned": scanned,
        "google_result": google_result,
        "incident_result": incident_result,
        "recommendation": recommendation,
    }


def reconcile_session(db: Session, session_id: int) -> dict:
    session = get_session(db, session_id)
    if not session:
        return {
            "total_expected": 0,
            "total_scanned": 0,
            "present_matched": 0,
            "expected_missing": 0,
            "unexpected": 0,
            "mismatches": 0,
            "duplicate_scans": 0,
            "review_needed": 0,
            "expected_states": {},
        }

    expected_rows = (
        db.query(ExpectedInventoryItem)
        .filter(
            ExpectedInventoryItem.session_id == session_id,
            or_(ExpectedInventoryItem.asset_tag.is_not(None), ExpectedInventoryItem.serial_number.is_not(None)),
        )
        .all()
    )
    scanned_rows = db.query(InventoryItem).filter(InventoryItem.session_id == session_id).all()

    matched_items = [item for item in scanned_rows if item.matched_expected_item_id is not None]
    matched_expected_ids = {item.matched_expected_item_id for item in matched_items}

    missing_expected_ids = [row.id for row in expected_rows if row.id not in matched_expected_ids]
    expected_states: dict[int, str] = {}
    for row in expected_rows:
        if row.id in missing_expected_ids:
            expected_states[row.id] = "Missing - Expected"
        else:
            linked = next((item for item in scanned_rows if item.matched_expected_item_id == row.id), None)
            expected_states[row.id] = linked.reconciliation_status if linked else "Present - Matched"

    present_matched = sum(1 for item in scanned_rows if item.reconciliation_status == "Present - Matched")
    unexpected = sum(1 for item in scanned_rows if item.reconciliation_status == "Present - Unexpected")
    mismatches = sum(1 for item in scanned_rows if item.reconciliation_status == "Mismatch - Review")
    duplicate_scans = sum(1 for item in scanned_rows if item.reconciliation_status == "Duplicate - Review")
    unknown = sum(1 for item in scanned_rows if item.reconciliation_status == "Unknown - Review")
    review_needed = mismatches + duplicate_scans + unknown + len(missing_expected_ids)

    return {
        "total_expected": len(expected_rows),
        "total_scanned": len(scanned_rows),
        "present_matched": present_matched,
        "expected_missing": len(missing_expected_ids),
        "unexpected": unexpected,
        "mismatches": mismatches,
        "duplicate_scans": duplicate_scans,
        "review_needed": review_needed,
        "expected_states": expected_states,
    }


def export_session_csv(db: Session, session_id: int) -> str:
    session = get_session(db, session_id)
    if not session:
        return ""

    rows = db.query(InventoryItem).filter(InventoryItem.session_id == session_id).order_by(InventoryItem.id.asc()).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "session_id",
        "campus",
        "room",
        "cart",
        "device_type",
        "asset_tag",
        "serial_number",
        "reconciliation_status",
        "matched_source_system",
        "comparison_notes",
    ])
    for row in rows:
        writer.writerow([
            row.session_id,
            row.campus,
            row.room,
            row.cart,
            row.device_type,
            row.asset_tag,
            row.serial_number,
            row.reconciliation_status,
            row.matched_source_system,
            row.comparison_notes,
        ])
    return buffer.getvalue()


def mark_session_complete(db: Session, session_id: int) -> None:
    session = get_session(db, session_id)
    if not session:
        return
    session.status = "completed"
    db.add(session)
    db.commit()


def seed_default_location_mappings(db: Session) -> None:
    exists = db.query(LocationMapping).first()
    if exists:
        return

    for row in _default_mappings():
        db.add(LocationMapping(**row))
    db.commit()


def seed_location_mappings_from_csv(db: Session, csv_path: str) -> int:
    with open(csv_path, "r", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        records = []
        for row in reader:
            row_data = {
                "campus": (row.get("campus") or "").strip(),
                "school_prefix": (row.get("school_prefix") or "").strip() or None,
                "room": (row.get("room") or "").strip() or None,
                "room_label": (row.get("room_label") or "").strip() or None,
                "cart": (row.get("cart") or "").strip() or None,
                "cart_label": (row.get("cart_label") or "").strip() or None,
                "mapping_type": (row.get("mapping_type") or "").strip() or "Room OU",
                "google_ou_path_display": (row.get("google_ou_path_display") or "").strip() or None,
                "google_ou_path_api": (row.get("google_ou_path_api") or "").strip() or None,
                "incident_iq_location_id": (row.get("incident_iq_location_id") or "").strip() or None,
                "incident_iq_location_name": (row.get("incident_iq_location_name") or "").strip() or None,
                "expected_location_label": (row.get("expected_location_label") or "").strip() or None,
                "is_active": (row.get("is_active") or "true").strip().lower() in {"true", "1", "yes", "y"},
                "notes": (row.get("notes") or "").strip() or None,
            }
            records.append(row_data)

    db.query(LocationMapping).delete()
    for row_data in records:
        db.add(LocationMapping(**row_data))
    db.commit()
    return len(records)


def update_google_device_placeholder(*args, **kwargs) -> dict:
    raise NotImplementedError("Google Admin updates are not enabled in this milestone.")


def update_incident_asset_placeholder(*args, **kwargs) -> dict:
    return {"enabled": False, "message": "Incident IQ updates are not enabled in this milestone."}


def _detect_duplicate_scan(db: Session, session_id: int, asset_tag: str | None, serial_number: str | None) -> bool:
    if not asset_tag and not serial_number:
        return False
    query = db.query(InventoryItem).filter(InventoryItem.session_id == session_id)
    if serial_number:
        if query.filter(func.lower(InventoryItem.serial_number) == serial_number.lower()).first():
            return True
    if asset_tag:
        if query.filter(func.lower(InventoryItem.asset_tag) == asset_tag.lower()).first():
            return True
    return False


def _create_audit_log(
    db: Session,
    actor: str,
    action: str,
    session: InventorySession,
    source_system: str,
    result: str,
    details: str,
    device_type: str | None = None,
    asset_tag: str | None = None,
    serial_number: str | None = None,
) -> None:
    record = AuditLog(
        actor=actor,
        action=action,
        campus=session.campus,
        room=session.room,
        cart=session.cart,
        device_type=device_type,
        asset_tag=asset_tag,
        serial_number=serial_number,
        source_system=source_system,
        result=result,
        details=details,
    )
    db.add(record)
    db.commit()


def _default_mappings() -> list[dict]:
    return [
        {
            "campus": "Kuban",
            "school_prefix": "KES",
            "room": "Room 14",
            "room_label": "KES - Room 14",
            "cart": None,
            "cart_label": None,
            "mapping_type": "Room OU",
            "google_ou_path_display": "/MSDAZ.NET/Kuban/KES Chromebook Carts/KES - Room 14",
            "google_ou_path_api": "/MSDAZ.NET/Kuban/KES Chromebook Carts/KES - Room 14",
            "incident_iq_location_id": "IIQ-KUB-RM14",
            "incident_iq_location_name": "Kuban > Room 14",
            "expected_location_label": "Kuban - Room 14",
            "is_active": True,
            "notes": None,
        },
        {
            "campus": "Kuban",
            "school_prefix": "KES",
            "room": "Resource Room",
            "room_label": "KES - Resource Room",
            "cart": None,
            "cart_label": None,
            "mapping_type": "Room OU",
            "google_ou_path_display": "/MSDAZ.NET/Kuban/KES Chromebook Carts/KES - Resource Room",
            "google_ou_path_api": "/MSDAZ.NET/Kuban/KES Chromebook Carts/KES - Resource Room",
            "incident_iq_location_id": "IIQ-KUB-RESOURCE",
            "incident_iq_location_name": "Kuban > Resource Room",
            "expected_location_label": "Kuban - Resource Room",
            "is_active": True,
            "notes": "Google description indicates Room 30 & 31",
        },
        {
            "campus": "Sullivan",
            "school_prefix": "SES",
            "room": "Room 14",
            "room_label": "SES - Room 14",
            "cart": None,
            "cart_label": None,
            "mapping_type": "Room OU",
            "google_ou_path_display": "/MSDAZ.NET/Sullivan/SES - Room 14",
            "google_ou_path_api": "/MSDAZ.NET/Sullivan/SES - Room 14",
            "incident_iq_location_id": "IIQ-SES-RM14",
            "incident_iq_location_name": "Sullivan > Room 14",
            "expected_location_label": "Sullivan - Room 14",
            "is_active": True,
            "notes": None,
        },
        {
            "campus": "Sullivan",
            "school_prefix": "SES",
            "room": "Room 31",
            "room_label": "Room 31",
            "cart": "Cart014-22",
            "cart_label": "Cart014-22",
            "mapping_type": "Cart OU",
            "google_ou_path_display": "/MSDAZ.NET/Sullivan/SES ChromeBook Carts/Cart014-22",
            "google_ou_path_api": "/MSDAZ.NET/Sullivan/SES ChromeBook Carts/Cart014-22",
            "incident_iq_location_id": "IIQ-SES-RM31",
            "incident_iq_location_name": "Sullivan > Room 31",
            "expected_location_label": "Sullivan - Room 31 - Cart014-22",
            "is_active": True,
            "notes": "Google OU description says Room 31",
        },
        {
            "campus": "Sullivan",
            "school_prefix": "SES",
            "room": "Storage",
            "room_label": "SES CB Storage",
            "cart": None,
            "cart_label": None,
            "mapping_type": "Storage OU",
            "google_ou_path_display": "/MSDAZ.NET/Sullivan/SES CB Storage",
            "google_ou_path_api": "/MSDAZ.NET/Sullivan/SES CB Storage",
            "incident_iq_location_id": "IIQ-SES-STORAGE",
            "incident_iq_location_name": "Sullivan > Chromebook Storage",
            "expected_location_label": "Sullivan - Chromebook Storage",
            "is_active": True,
            "notes": None,
        },
        {
            "campus": "District",
            "school_prefix": None,
            "room": "Holding Pattern",
            "room_label": "Chromebook Holding Pattern",
            "cart": None,
            "cart_label": None,
            "mapping_type": "Holding Pattern OU",
            "google_ou_path_display": "/MSDAZ.NET/Chromebook Holding Pattern",
            "google_ou_path_api": "/MSDAZ.NET/Chromebook Holding Pattern",
            "incident_iq_location_id": "IIQ-HOLDING",
            "incident_iq_location_name": "District > Holding Pattern",
            "expected_location_label": "District - Chromebook Holding Pattern",
            "is_active": True,
            "notes": "Chromebooks in fleet but not matching inventory.",
        },
        {
            "campus": "District",
            "school_prefix": None,
            "room": "Repair",
            "room_label": "Chromebooks in Repair",
            "cart": None,
            "cart_label": None,
            "mapping_type": "Repair OU",
            "google_ou_path_display": "/MSDAZ.NET/Chromebooks in Repair",
            "google_ou_path_api": "/MSDAZ.NET/Chromebooks in Repair",
            "incident_iq_location_id": "IIQ-REPAIR",
            "incident_iq_location_name": "District > Repair",
            "expected_location_label": "District - Chromebooks in Repair",
            "is_active": True,
            "notes": "Holding cell for Chromebooks in repair.",
        },
        {
            "campus": "District",
            "school_prefix": None,
            "room": "District Storage",
            "room_label": "District Storage",
            "cart": None,
            "cart_label": None,
            "mapping_type": "Storage OU",
            "google_ou_path_display": "/MSDAZ.NET/District Storage",
            "google_ou_path_api": "/MSDAZ.NET/District Storage",
            "incident_iq_location_id": "IIQ-DIST-STORAGE",
            "incident_iq_location_name": "District > Storage",
            "expected_location_label": "District - Storage",
            "is_active": True,
            "notes": None,
        },
        {
            "campus": "District",
            "school_prefix": None,
            "room": "Lost or Stolen Devices",
            "room_label": "Lost or Stolen Devices",
            "cart": None,
            "cart_label": None,
            "mapping_type": "Holding Pattern OU",
            "google_ou_path_display": "/MSDAZ.ORG/Lost or Stolen Devices",
            "google_ou_path_api": "/MSDAZ.ORG/Lost or Stolen Devices",
            "incident_iq_location_id": "IIQ-LOST-STOLEN",
            "incident_iq_location_name": "District > Lost/Stolen",
            "expected_location_label": "District - Lost or Stolen Devices",
            "is_active": True,
            "notes": None,
        },
        {
            "campus": "District",
            "school_prefix": None,
            "room": "Deprovisioned Chromebooks",
            "room_label": "Deprovisioned Chromebooks",
            "cart": None,
            "cart_label": None,
            "mapping_type": "Holding Pattern OU",
            "google_ou_path_display": "/MSDAZ.ORG/Deprovisioned Chromebooks",
            "google_ou_path_api": "/MSDAZ.ORG/Deprovisioned Chromebooks",
            "incident_iq_location_id": "IIQ-DEPROVISIONED",
            "incident_iq_location_name": "District > Deprovisioned",
            "expected_location_label": "District - Deprovisioned Chromebooks",
            "is_active": True,
            "notes": None,
        },
    ]
