import csv
import io
import re
from collections import defaultdict

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.config import get_settings
from app.connectors.interfaces import IncidentIQConnector
from app.models import AuditLog, ExpectedInventoryItem, InventoryItem, InventorySession, LocationMapping
from app.schemas import InventoryItemCreate, InventorySessionCreate
from app.services.connector_factory import get_google_connector, get_incident_iq_connector
from app.services.recommendation_service import compare_scanned_to_expected, build_recommendation

settings = get_settings()

SESSION_TYPES = ["Classroom", "Cart", "Storage", "Repair", "Audit"]
MAPPING_TYPES = ["Room OU", "Cart OU", "Storage OU", "Repair OU", "Holding Pattern OU"]
REVIEW_STATUSES = {"Mismatch - Review", "Duplicate - Review", "Unknown - Review"}


def normalize_text(value: str | None) -> str:
    """Normalize free-text values for robust comparisons."""
    if not value:
        return ""
    text = value.strip().lower()
    text = re.sub(r"[\u2010\u2011\u2012\u2013\u2014\u2015-]+", " ", text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalize_room(value: str | None) -> str:
    return normalize_text(value)


def generate_room_candidates(value: str | None) -> set[str]:
    base = normalize_room(value)
    if not base:
        return set()

    candidates = {base}
    digits_only = re.fullmatch(r"\d+", base)
    first_number = re.search(r"\d+", base)

    if digits_only:
        digits = digits_only.group(0)
        candidates.add(digits)
        candidates.add(f"room {digits}")
    elif first_number:
        digits = first_number.group(0)
        candidates.add(digits)
        candidates.add(f"room {digits}")

    return {item for item in candidates if item}


def list_campuses(db: Session) -> list[str]:
    rows = db.query(LocationMapping.campus).filter(LocationMapping.is_active.is_(True)).distinct().all()
    return sorted([row[0] for row in rows])


def list_location_mappings(db: Session, include_inactive: bool = True) -> list[LocationMapping]:
    query = db.query(LocationMapping)
    if not include_inactive:
        query = query.filter(LocationMapping.is_active.is_(True))
    return query.order_by(LocationMapping.campus.asc(), LocationMapping.mapping_type.asc(), LocationMapping.room_label.asc()).all()


def get_location_mapping(db: Session, mapping_id: int) -> LocationMapping | None:
    return db.query(LocationMapping).filter(LocationMapping.id == mapping_id).first()


def create_location_mapping(db: Session, data: dict) -> LocationMapping:
    mapping = LocationMapping(**data)
    db.add(mapping)
    db.commit()
    db.refresh(mapping)
    return mapping


def update_location_mapping(db: Session, mapping: LocationMapping, data: dict) -> LocationMapping:
    for key, value in data.items():
        setattr(mapping, key, value)
    db.add(mapping)
    db.commit()
    db.refresh(mapping)
    return mapping


def toggle_location_mapping_active(db: Session, mapping: LocationMapping) -> LocationMapping:
    mapping.is_active = not mapping.is_active
    db.add(mapping)
    db.commit()
    db.refresh(mapping)
    return mapping


def list_sessions(db: Session, limit: int = 20) -> list[InventorySession]:
    return db.query(InventorySession).order_by(InventorySession.created_at.desc()).limit(limit).all()


def get_session(db: Session, session_id: int) -> InventorySession | None:
    return db.query(InventorySession).filter(InventorySession.id == session_id).first()


def count_expected_physical_devices(db: Session, session_id: int) -> int:
    """Return the number of expected device rows with an asset tag or serial number.

    The preload always creates a Local Mapping row so the session has mapping context.
    That row should not count as inventory. This helper answers the field-work
    question: did Google Admin or Incident IQ actually return any devices to audit?
    """
    return (
        db.query(ExpectedInventoryItem)
        .filter(ExpectedInventoryItem.session_id == session_id)
        .filter(or_(ExpectedInventoryItem.asset_tag.isnot(None), ExpectedInventoryItem.serial_number.isnot(None)))
        .count()
    )


def delete_session(db: Session, session_id: int, reason: str | None = None) -> bool:
    """Delete an inventory session and its child inventory/action rows.

    This is intentionally local-only. It does not write to Google Admin or Incident IQ.
    AuditLog rows are retained because they are independent historical records.
    """
    session = get_session(db, session_id)
    if not session:
        return False

    _create_audit_log(
        db=db,
        actor=settings.default_actor,
        action="session_delete",
        session=session,
        source_system="Local App",
        result="success",
        details=reason or "Inventory session deleted by user before completion.",
    )

    session = get_session(db, session_id)
    if not session:
        return False
    db.delete(session)
    db.commit()
    return True


def list_audit_logs(db: Session, limit: int = 100) -> list[AuditLog]:
    return db.query(AuditLog).order_by(AuditLog.timestamp.desc()).limit(limit).all()


def find_location_mapping(
    db: Session,
    campus: str,
    session_type: str,
    room: str | None,
    cart: str | None,
) -> list[LocationMapping]:
    campus_norm = normalize_text(campus)
    query = db.query(LocationMapping).filter(LocationMapping.is_active.is_(True))

    if session_type == "Classroom":
        query = query.filter(LocationMapping.mapping_type == "Room OU")
    elif session_type == "Cart":
        query = query.filter(LocationMapping.mapping_type == "Cart OU")
    elif session_type == "Storage":
        query = query.filter(LocationMapping.mapping_type == "Storage OU")
    elif session_type == "Repair":
        query = query.filter(LocationMapping.mapping_type == "Repair OU")
    else:
        query = query.filter(LocationMapping.mapping_type.in_(["Holding Pattern OU", "Storage OU", "Repair OU"]))

    all_candidates = query.order_by(LocationMapping.room_label.asc()).all()
    candidates = [
        row for row in all_candidates
        if normalize_text(row.campus) == campus_norm
    ]

    # Allow friendly campus names to match official building names.
    # Example: "Sullivan" should match "Sullivan Elementary School" and vice versa.
    if not candidates and campus_norm:
        candidates = [
            row for row in all_candidates
            if campus_norm in normalize_text(row.campus) or normalize_text(row.campus) in campus_norm
        ]

    if session_type in {"Classroom", "Cart"} and room:
        room_candidates = generate_room_candidates(room)
        exact_room_matches: list[LocationMapping] = []
        for row in candidates:
            mapped_rooms = {
                normalize_room(row.room),
                normalize_room(row.room_label),
                normalize_room(row.expected_location_label),
            }
            mapped_rooms = {value for value in mapped_rooms if value}
            if room_candidates.intersection(mapped_rooms):
                exact_room_matches.append(row)

        if exact_room_matches:
            candidates = exact_room_matches
        else:
            contains_matches: list[LocationMapping] = []
            for row in candidates:
                mapped_rooms = [
                    normalize_room(row.room),
                    normalize_room(row.room_label),
                    normalize_room(row.expected_location_label),
                ]
                mapped_rooms = [value for value in mapped_rooms if value]
                for room_candidate in room_candidates:
                    if not room_candidate:
                        continue
                    if any(room_candidate in mapped for mapped in mapped_rooms) or any(mapped in room_candidate for mapped in mapped_rooms):
                        contains_matches.append(row)
                        break

            if len(contains_matches) == 1:
                candidates = contains_matches
            elif len(contains_matches) > 1:
                candidates = contains_matches
            else:
                candidates = []

    if session_type == "Cart" and cart:
        cart_norm = normalize_text(cart)
        exact_cart_matches = [
            row for row in candidates
            if cart_norm and cart_norm in {normalize_text(row.cart), normalize_text(row.cart_label)}
        ]
        if exact_cart_matches:
            candidates = exact_cart_matches
        else:
            contains_cart_matches = [
                row for row in candidates
                if cart_norm and (
                    cart_norm in normalize_text(row.cart)
                    or cart_norm in normalize_text(row.cart_label)
                    or normalize_text(row.cart) in cart_norm
                    or normalize_text(row.cart_label) in cart_norm
                )
            ]
            if len(contains_cart_matches) == 1:
                candidates = contains_cart_matches
            elif len(contains_cart_matches) > 1:
                candidates = contains_cart_matches
            else:
                candidates = []

    unique_by_id: dict[int, LocationMapping] = {row.id: row for row in candidates}
    return list(unique_by_id.values())


def create_session(db: Session, payload: InventorySessionCreate) -> InventorySession:
    mapping = None
    if payload.location_mapping_id:
        mapping = db.query(LocationMapping).filter(LocationMapping.id == payload.location_mapping_id).first()

    status = "Open" if mapping else "Unmapped - Review"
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


def preload_expected_inventory(db: Session, session_id: int) -> dict:
    session = get_session(db, session_id)
    if not session:
        return {"total": 0, "google_count": 0, "iiq_count": 0}

    db.query(ExpectedInventoryItem).filter(ExpectedInventoryItem.session_id == session_id).delete()
    db.commit()

    google_count = 0
    iiq_count = 0
    iiq_error = None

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
        assigned_user_email=None,
        assigned_user_id=None,
        assignment_source="None",
        status="Mapped" if session.location_mapping_id else "Unmapped",
        org_unit_path=session.google_ou_path_api,
        raw_summary=f"Session mapped to {session.expected_location_label or 'Unmapped'}",
    )
    db.add(local_row)

    google_connector = get_google_connector()
    if session.google_ou_path_api:
        try:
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
                    assigned_user_email=device.get("annotated_user") if device.get("annotated_user") and "@" in device.get("annotated_user") else None,
                    assigned_user_id=None,
                    assignment_source="Google Admin",
                    status=device.get("status"),
                    org_unit_path=device.get("org_unit_path"),
                    raw_summary=str(device),
                )
                db.add(row)
                google_count += 1
        except Exception as exc:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Error loading Google devices for session {session_id}: {str(exc)}")
            _create_audit_log(
                db=db,
                actor=settings.default_actor,
                action="expected_inventory_preload",
                session=session,
                source_system="Google Admin",
                result="error",
                details=f"Failed to load Google devices: {str(exc)}",
            )

    incident_connector = get_incident_iq_connector()
    if session.incident_iq_location_id:
        try:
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
                    assigned_user_email=asset.get("assigned_user_email"),
                    assigned_user_id=asset.get("assigned_user_id"),
                    assignment_source="Incident IQ",
                    status=asset.get("status"),
                    org_unit_path=None,
                    raw_summary=str(asset),
                )
                db.add(row)
                iiq_count += 1
        except Exception as exc:
            import logging
            logger = logging.getLogger(__name__)
            iiq_error = f"Failed to load Incident IQ assets: {str(exc)}"
            logger.warning(f"Error loading IIQ assets for session {session_id}: {str(exc)}")
            _create_audit_log(
                db=db,
                actor=settings.default_actor,
                action="expected_inventory_preload",
                session=session,
                source_system="Incident IQ",
                result="error",
                details=iiq_error,
            )

    db.commit()
    total = google_count + iiq_count
    result_details = f"Loaded {total} expected records: {google_count} from Google Admin, {iiq_count} from Incident IQ."
    if iiq_error:
        result_details += f" Warning: {iiq_error}"
    
    _create_audit_log(
        db=db,
        actor=settings.default_actor,
        action="expected_inventory_preload",
        session=session,
        source_system="System",
        result="success",
        details=result_details,
    )
    return {
        "total": total,
        "google_count": google_count,
        "iiq_count": iiq_count,
        "iiq_error": iiq_error,
    }


def refresh_expected_inventory(db: Session, session_id: int) -> dict:
    return preload_expected_inventory(db, session_id)


def _norm_identifier(value: str | None) -> str:
    return normalize_text(value)


def _physical_group_key(asset_tag: str | None, serial_number: str | None) -> str | None:
    serial_norm = _norm_identifier(serial_number)
    if serial_norm:
        return f"serial:{serial_norm}"
    asset_norm = _norm_identifier(asset_tag)
    if asset_norm:
        return f"asset:{asset_norm}"
    return None


def _has_iq_location_mismatch(session: InventorySession, iiq_row: ExpectedInventoryItem | None) -> bool:
    if not iiq_row or not iiq_row.location or not session.incident_iq_location_name:
        return False
    return normalize_text(session.incident_iq_location_name) != normalize_text(iiq_row.location)


def _recommended_action_for_match_status(match_status: str) -> str:
    actions = {
        "Match": "No action needed",
        "Missing in Incident IQ": "Create or link asset in Incident IQ",
        "Missing from Google Expected OU": "Review Google OU placement",
        "Asset Tag Mismatch": "Manual review required",
        "Serial Mismatch": "Manual review required",
        "Google OU Mismatch": "Move Google device after confirmation",
        "IIQ Location Mismatch": "Review IIQ asset location",
        "Review": "Update IIQ after confirmation",
    }
    return actions.get(match_status, "Manual review required")


def _assignment_match_status(google_user: str | None, iiq_user: str | None) -> str:
    google_norm = normalize_text(google_user)
    iiq_norm = normalize_text(iiq_user)
    if not google_norm and not iiq_norm:
        return "Not Assigned / Unknown"
    if google_norm and iiq_norm and google_norm == iiq_norm:
        return "Match"
    if iiq_norm and not google_norm:
        return "IIQ Assignment Only"
    if google_norm and not iiq_norm:
        return "Google Assignment Only"
    return "Assignment Mismatch"


def _recommended_action_for_assignment_status(assignment_match_status: str) -> str:
    actions = {
        "Not Assigned / Unknown": "No action needed",
        "Match": "No action needed",
        "IIQ Assignment Only": "Update Google annotated user after confirmation",
        "Google Assignment Only": "Update IIQ assigned user after confirmation",
        "Assignment Mismatch": "Review assignment mismatch",
    }
    return actions.get(assignment_match_status, "Review assignment mismatch")


def build_expected_inventory_views(db: Session, session_id: int) -> dict:
    session = get_session(db, session_id)
    if not session:
        return {
            "physical_devices": [],
            "chromebook_comparison": [],
            "raw_records": [],
            "expected_states": {},
            "summary_counts": {
                "physical_expected_devices": 0,
                "raw_source_records": 0,
                "chromebook_source_matches": 0,
                "chromebook_source_mismatches": 0,
                "missing_in_incident_iq": 0,
                "missing_from_google_expected_ou": 0,
            },
        }

    raw_records = (
        db.query(ExpectedInventoryItem)
        .filter(ExpectedInventoryItem.session_id == session_id)
        .order_by(ExpectedInventoryItem.id.asc())
        .all()
    )
    raw_device_records = [row for row in raw_records if row.serial_number or row.asset_tag]
    scanned_rows = db.query(InventoryItem).filter(InventoryItem.session_id == session_id).all()

    groups: dict[str, list[ExpectedInventoryItem]] = defaultdict(list)
    for row in raw_device_records:
        key = _physical_group_key(row.asset_tag, row.serial_number)
        if key:
            groups[key].append(row)

    scanned_by_key: dict[str, list[InventoryItem]] = defaultdict(list)
    for item in scanned_rows:
        serial_key = _physical_group_key(None, item.serial_number)
        asset_key = _physical_group_key(item.asset_tag, None)
        if serial_key:
            scanned_by_key[serial_key].append(item)
        if asset_key:
            scanned_by_key[asset_key].append(item)

    expected_states: dict[int, str] = {}
    physical_devices: list[dict] = []

    for key, records in groups.items():
        google_row = next((row for row in records if row.source_system == "Google Admin"), None)
        iiq_row = next((row for row in records if row.source_system == "Incident IQ"), None)
        preferred = google_row or iiq_row or records[0]

        device_type = preferred.device_type or "Unknown"
        google_asset = google_row.asset_tag if google_row else None
        google_serial = google_row.serial_number if google_row else None
        iiq_asset = iiq_row.asset_tag if iiq_row else None
        iiq_serial = iiq_row.serial_number if iiq_row else None

        canonical_asset = preferred.asset_tag or google_asset or iiq_asset
        canonical_serial = preferred.serial_number or google_serial or iiq_serial

        sources = []
        if google_row:
            sources.append("Google Admin")
        if iiq_row:
            sources.append("Incident IQ")
        sources_present = " + ".join(sources) if len(sources) == 2 else (sources[0] if sources else "Unknown")

        physical_status = "Review / Unknown"
        notes = ""
        is_chromebook = normalize_text(device_type) == "chromebook"
        if is_chromebook:
            if google_row and iiq_row:
                if google_serial and iiq_serial and _norm_identifier(google_serial) != _norm_identifier(iiq_serial):
                    physical_status = "Conflict - Serial Mismatch"
                    notes = "Google and Incident IQ serial values differ."
                elif google_asset and iiq_asset and _norm_identifier(google_asset) != _norm_identifier(iiq_asset):
                    physical_status = "Review - Asset Tag Mismatch"
                    notes = "Google and Incident IQ asset tags differ."
                elif session.google_ou_path_api and google_row.org_unit_path and normalize_text(session.google_ou_path_api) != normalize_text(google_row.org_unit_path):
                    physical_status = "Review - Google OU Mismatch"
                    notes = "Google device OU differs from the session expected OU."
                elif _has_iq_location_mismatch(session, iiq_row):
                    physical_status = "Review - IIQ Location Mismatch"
                    notes = "Incident IQ location differs from session expected location."
                else:
                    physical_status = "Good"
            elif google_row and not iiq_row:
                physical_status = "Review - Missing in Incident IQ"
            elif iiq_row and not google_row:
                physical_status = "Review - Missing from Google expected OU"
        else:
            if iiq_row:
                if _has_iq_location_mismatch(session, iiq_row):
                    physical_status = "Review - IIQ Location Mismatch"
                    notes = "Incident IQ location differs from session expected location."
                else:
                    physical_status = "Good"

        expected_keys: set[str] = set()
        for row in records:
            serial_key = _physical_group_key(None, row.serial_number)
            asset_key = _physical_group_key(row.asset_tag, None)
            if serial_key:
                expected_keys.add(serial_key)
            if asset_key:
                expected_keys.add(asset_key)

        is_scanned = any(scanned_by_key.get(expected_key) for expected_key in expected_keys)
        if is_scanned:
            scan_state = "Present - Matched"
        else:
            if session.status in {"Reconciled", "Completed"}:
                scan_state = "Missing - Expected"
            else:
                scan_state = "Not Scanned"

        for row in records:
            expected_states[row.id] = scan_state

        physical_devices.append(
            {
                "key": key,
                "device_type": device_type,
                "asset_tag": canonical_asset,
                "serial_number": canonical_serial,
                "sources_present": sources_present,
                "google_ou_path": google_row.org_unit_path if google_row else None,
                "incident_iq_location": iiq_row.location if iiq_row else None,
                "google_annotated_user": google_row.assigned_user if google_row else None,
                "iiq_assigned_user": iiq_row.assigned_user if iiq_row else None,
                "assigned_user": (iiq_row.assigned_user if iiq_row and iiq_row.assigned_user else (google_row.assigned_user if google_row and google_row.assigned_user else None)),
                "assigned_user_email": (iiq_row.assigned_user_email if iiq_row and iiq_row.assigned_user_email else (google_row.assigned_user_email if google_row and google_row.assigned_user_email else None)),
                "assigned_user_id": (iiq_row.assigned_user_id if iiq_row and iiq_row.assigned_user_id else (google_row.assigned_user_id if google_row and google_row.assigned_user_id else None)),
                "assignment_source": (
                    "Incident IQ"
                    if iiq_row and iiq_row.assigned_user
                    else ("Google Admin" if google_row and google_row.assigned_user else "None")
                ),
                "physical_inventory_status": physical_status,
                "scan_state": scan_state,
                "notes": notes,
                "matched_expected_item_id": preferred.id,
            }
        )

    google_chromebooks = [
        row for row in raw_device_records
        if row.source_system == "Google Admin" and normalize_text(row.device_type) == "chromebook"
    ]
    iiq_chromebooks = [
        row for row in raw_device_records
        if row.source_system == "Incident IQ" and normalize_text(row.device_type) == "chromebook"
    ]

    iiq_by_serial = {normalize_text(row.serial_number): row for row in iiq_chromebooks if row.serial_number}
    iiq_by_asset = {normalize_text(row.asset_tag): row for row in iiq_chromebooks if row.asset_tag}
    used_iiq_ids: set[int] = set()
    chromebook_comparison: list[dict] = []

    for google in google_chromebooks:
        match = None
        serial_key = normalize_text(google.serial_number)
        asset_key = normalize_text(google.asset_tag)
        if serial_key and serial_key in iiq_by_serial:
            match = iiq_by_serial[serial_key]
        elif asset_key and asset_key in iiq_by_asset:
            match = iiq_by_asset[asset_key]

        match_status = "Review"
        if not match:
            match_status = "Missing in Incident IQ"
        else:
            used_iiq_ids.add(match.id)
            if google.serial_number and match.serial_number and normalize_text(google.serial_number) != normalize_text(match.serial_number):
                match_status = "Serial Mismatch"
            elif google.asset_tag and match.asset_tag and normalize_text(google.asset_tag) != normalize_text(match.asset_tag):
                match_status = "Asset Tag Mismatch"
            elif session.google_ou_path_api and google.org_unit_path and normalize_text(session.google_ou_path_api) != normalize_text(google.org_unit_path):
                match_status = "Google OU Mismatch"
            elif _has_iq_location_mismatch(session, match):
                match_status = "IIQ Location Mismatch"
            else:
                match_status = "Match"

        chromebook_comparison.append(
            {
                "google_asset_tag": google.asset_tag,
                "google_serial": google.serial_number,
                "google_ou": google.org_unit_path,
                "google_status": google.status,
                "google_annotated_user": google.assigned_user,
                "iiq_asset_tag": match.asset_tag if match else None,
                "iiq_serial": match.serial_number if match else None,
                "iiq_location": match.location if match else None,
                "iiq_status": match.status if match else None,
                "iiq_assigned_user": match.assigned_user if match else None,
                "iiq_assigned_user_email": match.assigned_user_email if match else None,
                "iiq_assigned_user_id": match.assigned_user_id if match else None,
                "match_status": match_status,
                "assignment_match_status": _assignment_match_status(google.assigned_user, match.assigned_user if match else None),
                "recommended_action": _recommended_action_for_match_status(match_status),
            }
        )

    for iiq in iiq_chromebooks:
        if iiq.id in used_iiq_ids:
            continue
        match_status = "Missing from Google Expected OU"
        chromebook_comparison.append(
            {
                "google_asset_tag": None,
                "google_serial": None,
                "google_ou": None,
                "google_status": None,
                "google_annotated_user": None,
                "iiq_asset_tag": iiq.asset_tag,
                "iiq_serial": iiq.serial_number,
                "iiq_location": iiq.location,
                "iiq_status": iiq.status,
                "iiq_assigned_user": iiq.assigned_user,
                "iiq_assigned_user_email": iiq.assigned_user_email,
                "iiq_assigned_user_id": iiq.assigned_user_id,
                "match_status": match_status,
                "assignment_match_status": _assignment_match_status(None, iiq.assigned_user),
                "recommended_action": _recommended_action_for_match_status(match_status),
            }
        )

    for row in chromebook_comparison:
        assignment_recommendation = _recommended_action_for_assignment_status(row["assignment_match_status"])
        if row["recommended_action"] == "No action needed" and assignment_recommendation != "No action needed":
            row["recommended_action"] = assignment_recommendation
        elif assignment_recommendation == "Review assignment mismatch":
            row["recommended_action"] = assignment_recommendation

    chromebook_source_matches = sum(1 for row in chromebook_comparison if row["match_status"] == "Match")
    chromebook_source_mismatches = len(chromebook_comparison) - chromebook_source_matches
    missing_in_iiq = sum(1 for row in chromebook_comparison if row["match_status"] == "Missing in Incident IQ")
    missing_from_google = sum(1 for row in chromebook_comparison if row["match_status"] == "Missing from Google Expected OU")

    return {
        "physical_devices": sorted(physical_devices, key=lambda row: (normalize_text(row["device_type"]), normalize_text(row["serial_number"]), normalize_text(row["asset_tag"]))),
        "chromebook_comparison": chromebook_comparison,
        "raw_records": raw_records,
        "expected_states": expected_states,
        "summary_counts": {
            "physical_expected_devices": len(physical_devices),
            "raw_source_records": len(raw_records),
            "chromebook_source_matches": chromebook_source_matches,
            "chromebook_source_mismatches": chromebook_source_mismatches,
            "missing_in_incident_iq": missing_in_iiq,
            "missing_from_google_expected_ou": missing_from_google,
        },
    }


def scan_inventory_item(db: Session, session_id: int, payload: InventoryItemCreate) -> dict:
    session = get_session(db, session_id)
    if not session:
        raise ValueError("Session not found")
    if session.status == "Completed":
        raise ValueError("Session is completed. Reopen the session to add new scans.")

    cleaned_device_type = (payload.device_type or "").strip()
    if not cleaned_device_type or cleaned_device_type.lower() == "unknown":
        cleaned_device_type = "Unknown"

    cleaned_device_role = (payload.device_role or "").strip() or "Unspecified"

    scanned = {
        "device_type": cleaned_device_type,
        "device_role": cleaned_device_role,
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
    inventory_views = build_expected_inventory_views(db, session.id)
    physical_candidates = [
        {
            "id": row["matched_expected_item_id"],
            "source_system": "Physical Summary",
            "asset_tag": row.get("asset_tag"),
            "serial_number": row.get("serial_number"),
        }
        for row in inventory_views["physical_devices"]
    ]
    expected_result = compare_scanned_to_expected(scanned, [
        {
            "id": row.id,
            "source_system": row.source_system,
            "asset_tag": row.asset_tag,
            "serial_number": row.serial_number,
        }
        for row in expected_rows
    ] if not physical_candidates else physical_candidates)

    google_result = None
    incident_result = None

    reconciliation_status = expected_result.get("status")
    matched_expected = expected_result.get("matched_expected")
    comparison_notes = expected_result.get("notes")

    matched_expected_row = None
    if matched_expected and matched_expected.get("id"):
        matched_expected_row = db.query(ExpectedInventoryItem).filter(ExpectedInventoryItem.id == matched_expected["id"]).first()

    if duplicate:
        reconciliation_status = "Duplicate - Review"
        comparison_notes = "Duplicate scan detected by asset tag or serial number."
        _create_audit_log(
            db=db,
            actor=settings.default_actor,
            action="duplicate_scan",
            session=session,
            device_type=scanned["device_type"],
            asset_tag=scanned["asset_tag"],
            serial_number=scanned["serial_number"],
            source_system="Local",
            result="warning",
            details="Duplicate scan detected. Item marked as Duplicate - Review.",
        )
    elif reconciliation_status == "Present - Matched":
        matched_key = _physical_group_key(scanned["asset_tag"], scanned["serial_number"])
        matched_physical = next((row for row in inventory_views["physical_devices"] if row["key"] == matched_key), None)
        if matched_physical and matched_physical["physical_inventory_status"].startswith(("Review", "Conflict")):
            comparison_notes = f"Present - Matched with review: {matched_physical['physical_inventory_status']}."
    elif not reconciliation_status:
        google_connector = get_google_connector()
        incident_connector = get_incident_iq_connector()

        should_lookup_google = scanned["device_type"].lower() in {"chromebook", "unknown"}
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

        incident_result, incident_match_note = _search_incident_iq_with_fallback(
            connector=incident_connector,
            asset_tag=scanned["asset_tag"],
            serial_number=scanned["serial_number"],
            is_chromebook=scanned["device_type"].lower() == "chromebook",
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
            if session.status == "Unmapped - Review" and len(expected_rows) == 0:
                comparison_notes = "Asset found by fallback lookup, but session has no mapped expected inventory."
            else:
                comparison_notes = "Asset found via fallback search but not in expected inventory for this location."
            if incident_match_note:
                comparison_notes = f"{comparison_notes} {incident_match_note}".strip()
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
        assigned_user=(matched_expected_row.assigned_user if matched_expected_row else None) or (incident_result.get("assigned_user") if incident_result else None) or (google_result.get("annotated_user") if google_result else None) or session.assigned_user,
        assigned_user_email=(matched_expected_row.assigned_user_email if matched_expected_row else None) or (incident_result.get("assigned_user_email") if incident_result else None),
        assigned_user_id=(matched_expected_row.assigned_user_id if matched_expected_row else None) or (incident_result.get("assigned_user_id") if incident_result else None),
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



def find_scanned_item_for_expected(db: Session, session_id: int, expected_item: ExpectedInventoryItem) -> InventoryItem | None:
    """Return an existing scanned/verified item that matches an expected row by asset tag or serial."""
    asset_key = normalize_text(expected_item.asset_tag)
    serial_key = normalize_text(expected_item.serial_number)
    if not asset_key and not serial_key:
        return None

    rows = db.query(InventoryItem).filter(InventoryItem.session_id == session_id).all()
    for row in rows:
        if serial_key and normalize_text(row.serial_number) == serial_key:
            return row
        if asset_key and normalize_text(row.asset_tag) == asset_key:
            return row
    return None


def verify_expected_item_present(db: Session, session_id: int, expected_item_id: int, actor: str | None = None) -> dict:
    """Mark an expected device as physically found by creating a matched scan row if needed.

    This is intentionally local-only. It does not write to Google Admin or Incident IQ.
    It gives the room checklist a fast "Found" action without duplicating scans.
    """
    session = get_session(db, session_id)
    if not session:
        return {"success": False, "message": "Session not found.", "created": False, "item": None}
    if session.status == "Completed":
        return {"success": False, "message": "Session is completed. Reopen it before changing the room checklist.", "created": False, "item": None}

    expected = (
        db.query(ExpectedInventoryItem)
        .filter(ExpectedInventoryItem.id == expected_item_id, ExpectedInventoryItem.session_id == session_id)
        .first()
    )
    if not expected:
        return {"success": False, "message": "Expected inventory row not found.", "created": False, "item": None}
    if not expected.asset_tag and not expected.serial_number:
        return {"success": False, "message": "Expected row has no asset tag or serial number to verify.", "created": False, "item": None}

    existing = find_scanned_item_for_expected(db, session_id, expected)
    if existing:
        return {
            "success": True,
            "message": "Device was already marked found in this room.",
            "created": False,
            "item": existing,
        }

    item = InventoryItem(
        session_id=session.id,
        device_type=expected.device_type or "Unknown",
        device_role=expected.device_role or "Expected Device",
        asset_tag=(expected.asset_tag or "").strip() or None,
        serial_number=(expected.serial_number or "").strip() or None,
        campus=session.campus,
        room=session.room or "",
        cart=session.cart,
        assigned_user=expected.assigned_user or session.assigned_user,
        assigned_user_email=expected.assigned_user_email,
        assigned_user_id=expected.assigned_user_id,
        status="Verified",
        notes="Verified present from room checklist.",
        reconciliation_status="Present - Matched",
        matched_expected_item_id=expected.id,
        matched_source_system=expected.source_system,
        comparison_notes="Verified present from room checklist.",
    )
    db.add(item)
    db.commit()
    db.refresh(item)

    _create_audit_log(
        db=db,
        actor=actor or settings.default_actor,
        action="room_checklist_verified_found",
        session=session,
        source_system="Local App",
        result="success",
        details="Expected device marked found from the room checklist.",
        device_type=item.device_type,
        asset_tag=item.asset_tag,
        serial_number=item.serial_number,
    )

    return {"success": True, "message": "Device marked found in this room.", "created": True, "item": item}


def verify_expected_items_present(db: Session, session_id: int, expected_item_ids: list[int], actor: str | None = None) -> dict:
    """Bulk mark selected expected devices as found."""
    created = 0
    already_found = 0
    failed = 0
    messages: list[str] = []

    # Preserve order but avoid duplicate IDs from repeated form submissions.
    seen: set[int] = set()
    unique_ids: list[int] = []
    for raw_id in expected_item_ids:
        try:
            expected_id = int(raw_id)
        except (TypeError, ValueError):
            failed += 1
            continue
        if expected_id not in seen:
            seen.add(expected_id)
            unique_ids.append(expected_id)

    for expected_id in unique_ids:
        result = verify_expected_item_present(db, session_id, expected_id, actor=actor)
        if result.get("success"):
            if result.get("created"):
                created += 1
            else:
                already_found += 1
        else:
            failed += 1
            if result.get("message"):
                messages.append(result["message"])

    return {
        "success": failed == 0,
        "created": created,
        "already_found": already_found,
        "failed": failed,
        "message": "; ".join(messages[:3]) if messages else "",
    }



def find_expected_item_by_identifier(db: Session, session_id: int, identifier: str | None) -> ExpectedInventoryItem | None:
    """Find an expected row in this session by asset tag or serial number."""
    ident = normalize_text(identifier)
    if not ident:
        return None

    rows = (
        db.query(ExpectedInventoryItem)
        .filter(ExpectedInventoryItem.session_id == session_id)
        .order_by(ExpectedInventoryItem.source_system.asc(), ExpectedInventoryItem.id.asc())
        .all()
    )
    for row in rows:
        if row.asset_tag and normalize_text(row.asset_tag) == ident:
            return row
        if row.serial_number and normalize_text(row.serial_number) == ident:
            return row
    return None


def quick_scan_identifier(
    db: Session,
    session_id: int,
    identifier: str | None,
    device_type: str | None = "Chromebook",
    identifier_kind: str | None = "auto",
    notes: str | None = None,
    actor: str | None = None,
) -> dict:
    """Fast one-field scan workflow for walking room audits.

    If the scanned identifier matches expected inventory, this marks the device found without
    requiring the full manual scan form. If it does not match expected inventory, it records
    the device as a scanned item so the existing reconciliation/update workflows can handle it.
    """
    session = get_session(db, session_id)
    if not session:
        return {"success": False, "message": "Session not found.", "matched_expected": False, "item": None}
    if session.status == "Completed":
        return {
            "success": False,
            "message": "Room is completed. Reopen it before scanning more devices.",
            "matched_expected": False,
            "item": None,
        }

    cleaned_identifier = (identifier or "").strip()
    if not cleaned_identifier:
        return {"success": False, "message": "Scan or enter an asset tag or serial number.", "matched_expected": False, "item": None}

    expected = find_expected_item_by_identifier(db, session_id, cleaned_identifier)
    if expected:
        result = verify_expected_item_present(db, session_id, expected.id, actor=actor)
        result["matched_expected"] = True
        if result.get("success"):
            label = expected.asset_tag or expected.serial_number or cleaned_identifier
            if result.get("created"):
                result["message"] = f"Found: {label} was checked off for this room."
            else:
                result["message"] = f"Already found: {label} was already checked off."
        return result

    kind = normalize_text(identifier_kind) or "auto"
    asset_tag = None
    serial_number = None
    if kind == "serial":
        serial_number = cleaned_identifier
    else:
        # Auto defaults to asset tag for unmatched scans because district barcode labels are
        # usually asset tags. Use the Serial option when scanning a manufacturer serial.
        asset_tag = cleaned_identifier

    payload = InventoryItemCreate(
        device_type=(device_type or "Unknown").strip() or "Unknown",
        device_role="Quick Scan",
        asset_tag=asset_tag,
        serial_number=serial_number,
        notes=notes or "Quick scan from room audit.",
    )
    comparison = scan_inventory_item(db=db, session_id=session_id, payload=payload)
    item = comparison.get("item")
    status = getattr(item, "reconciliation_status", "Unknown - Review")
    if status == "Present - Unexpected":
        message = f"Extra/wrong-room device recorded: {cleaned_identifier}. Review update options."
    elif status == "Duplicate - Review":
        message = f"Duplicate scan: {cleaned_identifier} was already scanned or checked off."
    elif status == "Present - Matched":
        message = f"Found: {cleaned_identifier} matched this room."
    else:
        message = f"Device recorded for review: {cleaned_identifier}."

    return {
        "success": True,
        "message": message,
        "matched_expected": False,
        "item": item,
        "comparison": comparison,
        "status": status,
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
    inventory_views = build_expected_inventory_views(db, session_id)
    expected_states: dict[int, str] = inventory_views["expected_states"]

    not_scanned = sum(1 for row in inventory_views["physical_devices"] if row["scan_state"] == "Not Scanned")
    missing_after_reconcile = sum(1 for row in inventory_views["physical_devices"] if row["scan_state"] == "Missing - Expected")

    present_matched = sum(1 for item in scanned_rows if item.reconciliation_status == "Present - Matched")
    unexpected = sum(1 for item in scanned_rows if item.reconciliation_status == "Present - Unexpected")
    mismatches = sum(1 for item in scanned_rows if item.reconciliation_status == "Mismatch - Review")
    duplicate_scans = sum(1 for item in scanned_rows if item.reconciliation_status == "Duplicate - Review")
    unknown = sum(1 for item in scanned_rows if item.reconciliation_status == "Unknown - Review")
    review_needed = mismatches + duplicate_scans + unknown + missing_after_reconcile + inventory_views["summary_counts"]["chromebook_source_mismatches"]

    return {
        "total_expected": len(expected_rows),
        "total_scanned": len(scanned_rows),
        "present_matched": present_matched,
        "expected_missing": missing_after_reconcile,
        "not_scanned": not_scanned,
        "unexpected": unexpected,
        "mismatches": mismatches,
        "duplicate_scans": duplicate_scans,
        "review_needed": review_needed,
        "expected_states": expected_states,
        "physical_expected_devices": inventory_views["summary_counts"]["physical_expected_devices"],
        "raw_source_records": inventory_views["summary_counts"]["raw_source_records"],
        "missing_after_reconcile": missing_after_reconcile,
        "chromebook_source_matches": inventory_views["summary_counts"]["chromebook_source_matches"],
        "chromebook_source_mismatches": inventory_views["summary_counts"]["chromebook_source_mismatches"],
        "missing_in_incident_iq": inventory_views["summary_counts"]["missing_in_incident_iq"],
        "missing_from_google_expected_ou": inventory_views["summary_counts"]["missing_from_google_expected_ou"],
    }


def export_session_csv(db: Session, session_id: int) -> str:
    """Export scanned inventory items with full session metadata."""
    session = get_session(db, session_id)
    if not session:
        return ""

    rows = db.query(InventoryItem).filter(InventoryItem.session_id == session_id).order_by(InventoryItem.id.asc()).all()
    expected_by_id = {
        row.id: row
        for row in db.query(ExpectedInventoryItem).filter(ExpectedInventoryItem.session_id == session_id).all()
    }
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "session_id",
        "campus",
        "room",
        "cart",
        "session_type",
        "expected_location_label",
        "google_ou_path_display",
        "incident_iq_location_name",
        "device_type",
        "device_role",
        "asset_tag",
        "serial_number",
        "scanned_status",
        "reconciliation_status",
        "matched_source_system",
        "comparison_notes",
        "assigned_user",
        "assigned_user_email",
        "assigned_user_id",
        "assignment_source",
        "notes",
        "created_at",
    ])
    for row in rows:
        matched_expected = expected_by_id.get(row.matched_expected_item_id) if row.matched_expected_item_id else None
        writer.writerow([
            row.session_id,
            session.campus,
            session.room,
            session.cart,
            session.session_type,
            session.expected_location_label,
            session.google_ou_path_display,
            session.incident_iq_location_name,
            row.device_type,
            row.device_role,
            row.asset_tag,
            row.serial_number,
            row.status,
            row.reconciliation_status,
            row.matched_source_system,
            row.comparison_notes,
            row.assigned_user,
            row.assigned_user_email,
            row.assigned_user_id,
            matched_expected.assignment_source if matched_expected else None,
            row.notes,
            row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else "",
        ])
    return buffer.getvalue()


def export_expected_csv(db: Session, session_id: int) -> str:
    """Export expected inventory items for this session."""
    session = get_session(db, session_id)
    if not session:
        return ""

    rows = (
        db.query(ExpectedInventoryItem)
        .filter(ExpectedInventoryItem.session_id == session_id)
        .order_by(ExpectedInventoryItem.id.asc())
        .all()
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "session_id",
        "source_system",
        "device_type",
        "asset_tag",
        "serial_number",
        "external_id",
        "location",
        "org_unit_path",
        "assigned_user",
        "assigned_user_email",
        "assigned_user_id",
        "assignment_source",
        "status",
        "created_at",
    ])
    for row in rows:
        writer.writerow([
            row.session_id,
            row.source_system,
            row.device_type,
            row.asset_tag,
            row.serial_number,
            row.external_id,
            row.location,
            row.org_unit_path,
            row.assigned_user,
            row.assigned_user_email,
            row.assigned_user_id,
            row.assignment_source,
            row.status,
            row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else "",
        ])
    return buffer.getvalue()


def export_reconciliation_csv(db: Session, session_id: int) -> str:
    """Export a merged reconciliation report: expected vs scanned side by side."""
    session = get_session(db, session_id)
    if not session:
        return ""

    summary = reconcile_session(db, session_id)
    expected_rows = (
        db.query(ExpectedInventoryItem)
        .filter(
            ExpectedInventoryItem.session_id == session_id,
            or_(ExpectedInventoryItem.asset_tag.is_not(None), ExpectedInventoryItem.serial_number.is_not(None)),
        )
        .order_by(ExpectedInventoryItem.id.asc())
        .all()
    )
    scanned_rows = db.query(InventoryItem).filter(InventoryItem.session_id == session_id).all()
    views = build_expected_inventory_views(db, session_id)
    comparison_by_key: dict[str, dict] = {}
    for row in views["chromebook_comparison"]:
        key = _physical_group_key(row.get("google_asset_tag") or row.get("iiq_asset_tag"), row.get("google_serial") or row.get("iiq_serial"))
        if key:
            comparison_by_key[key] = row
    scanned_by_expected: dict[int, InventoryItem] = {
        item.matched_expected_item_id: item for item in scanned_rows if item.matched_expected_item_id
    }

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "session_id",
        "expected_source",
        "expected_device_type",
        "expected_asset_tag",
        "expected_serial",
        "scanned_device_type",
        "scanned_asset_tag",
        "scanned_serial",
        "reconciliation_status",
        "comparison_notes",
        "expected_assigned_user",
        "expected_assigned_user_email",
        "expected_assigned_user_id",
        "expected_assignment_source",
        "scanned_assigned_user",
        "scanned_assigned_user_email",
        "scanned_assigned_user_id",
        "assignment_match_status",
    ])
    for exp in expected_rows:
        scan = scanned_by_expected.get(exp.id)
        scan_state = summary["expected_states"].get(exp.id, "Not Scanned")
        comparison_row = comparison_by_key.get(_physical_group_key(exp.asset_tag, exp.serial_number))
        writer.writerow([
            session_id,
            exp.source_system,
            exp.device_type,
            exp.asset_tag,
            exp.serial_number,
            scan.device_type if scan else "",
            scan.asset_tag if scan else "",
            scan.serial_number if scan else "",
            scan_state,
            scan.comparison_notes if scan else "",
            exp.assigned_user,
            exp.assigned_user_email,
            exp.assigned_user_id,
            exp.assignment_source,
            scan.assigned_user if scan else "",
            scan.assigned_user_email if scan else "",
            scan.assigned_user_id if scan else "",
            comparison_row.get("assignment_match_status") if comparison_row else "",
        ])
    # Add unexpected scans at the bottom
    for item in scanned_rows:
        if item.matched_expected_item_id is None:
            writer.writerow([
                session_id,
                "",
                "",
                "",
                "",
                item.device_type,
                item.asset_tag,
                item.serial_number,
                item.reconciliation_status,
                item.comparison_notes,
                "",
                "",
                "",
                "",
                item.assigned_user,
                item.assigned_user_email,
                item.assigned_user_id,
                "",
            ])
    return buffer.getvalue()


def mark_session_complete(db: Session, session_id: int) -> None:
    session = get_session(db, session_id)
    if not session:
        return
    session.status = "Completed"
    db.add(session)
    db.commit()
    _create_audit_log(
        db=db,
        actor=settings.default_actor,
        action="session_complete",
        session=session,
        source_system="System",
        result="success",
        details="Session marked as Completed.",
    )


def reopen_session(db: Session, session_id: int) -> None:
    session = get_session(db, session_id)
    if not session:
        return
    session.status = "Open"
    db.add(session)
    db.commit()
    _create_audit_log(
        db=db,
        actor=settings.default_actor,
        action="session_reopen",
        session=session,
        source_system="System",
        result="success",
        details="Session reopened.",
    )


def run_reconcile_session(db: Session, session_id: int) -> dict:
    """Explicitly reconcile: compute summary, set status to Reconciled, and log."""
    summary = reconcile_session(db, session_id)
    session = get_session(db, session_id)
    if session:
        session.status = "Reconciled"
        db.add(session)
        db.commit()
        _create_audit_log(
            db=db,
            actor=settings.default_actor,
            action="session_reconcile",
            session=session,
            source_system="System",
            result="success",
            details=(
                f"Reconciled: {summary['present_matched']} matched, "
                f"{summary['expected_missing']} missing, "
                f"{summary['unexpected']} unexpected, "
                f"{summary['mismatches']} mismatches."
            ),
        )
    return summary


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


def _search_incident_iq_with_fallback(
    connector: IncidentIQConnector,
    asset_tag: str | None,
    serial_number: str | None,
    is_chromebook: bool,
) -> tuple[dict, str | None]:
    """Search Incident IQ with cross-field fallback for non-Chromebook assets."""
    result = connector.search_asset(asset_tag=asset_tag, serial_number=serial_number)
    if result.get("found"):
        if asset_tag and result.get("asset_tag") == asset_tag:
            return result, "Matched in Incident IQ by asset tag."
        if serial_number and result.get("serial_number") == serial_number:
            return result, "Matched in Incident IQ by serial number."
        return result, None

    if is_chromebook:
        return result, None

    if asset_tag and not serial_number:
        swapped = connector.search_asset(asset_tag=None, serial_number=asset_tag)
        if swapped.get("found"):
            return swapped, "Matched in Incident IQ by serial number using the provided asset tag value."

    if serial_number and not asset_tag:
        swapped = connector.search_asset(asset_tag=serial_number, serial_number=None)
        if swapped.get("found"):
            return swapped, "Matched in Incident IQ by asset tag using the provided serial number value."

    return result, None


def log_scan_error(
    db: Session,
    session: InventorySession,
    message: str,
    device_type: str | None,
    asset_tag: str | None,
    serial_number: str | None,
) -> None:
    _create_audit_log(
        db=db,
        actor=settings.default_actor,
        action="Scan Error",
        session=session,
        source_system="System",
        result="error",
        details=message,
        device_type=device_type,
        asset_tag=asset_tag,
        serial_number=serial_number,
    )


def assign_mapping_to_session(db: Session, session_id: int, mapping_id: int) -> dict:
    session = get_session(db, session_id)
    mapping = get_location_mapping(db, mapping_id)
    if not session or not mapping:
        return {"assigned": False, "preload": {"total": 0, "google_count": 0, "iiq_count": 0}}

    session.location_mapping_id = mapping.id
    session.google_ou_path_display = mapping.google_ou_path_display
    session.google_ou_path_api = mapping.google_ou_path_api
    session.incident_iq_location_id = mapping.incident_iq_location_id
    session.incident_iq_location_name = mapping.incident_iq_location_name
    session.expected_location_label = mapping.expected_location_label
    session.status = "Open"
    db.add(session)
    db.commit()

    preload = preload_expected_inventory(db, session.id)
    _create_audit_log(
        db=db,
        actor=settings.default_actor,
        action="mapping_assigned",
        session=session,
        source_system="Local Mapping",
        result="success",
        details=f"Assigned mapping #{mapping.id} to session and preloaded expected inventory.",
    )
    return {"assigned": True, "preload": preload}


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


def get_last_scanned_item(db: Session, session_id: int) -> InventoryItem | None:
    """Return the most recently scanned/verified item for a session."""
    return (
        db.query(InventoryItem)
        .filter(InventoryItem.session_id == session_id)
        .order_by(InventoryItem.created_at.desc(), InventoryItem.id.desc())
        .first()
    )


def undo_last_scan(db: Session, session_id: int, actor: str | None = None) -> dict:
    """Delete the most recent local scan/verification row for a room audit.

    This is local-only. It does not write to Google Admin or Incident IQ.
    It exists for barcode-scanner workflows where accidental double scans happen.
    """
    session = get_session(db, session_id)
    if not session:
        return {"success": False, "message": "Session not found."}
    if session.status == "Completed":
        return {"success": False, "message": "Room is completed. Reopen it before undoing scans."}

    item = get_last_scanned_item(db, session_id)
    if not item:
        return {"success": False, "message": "No scanned items found to undo."}

    label = item.asset_tag or item.serial_number or f"scan #{item.id}"
    device_type = item.device_type
    asset_tag = item.asset_tag
    serial_number = item.serial_number
    reconciliation_status = item.reconciliation_status

    db.delete(item)
    db.commit()

    _create_audit_log(
        db=db,
        actor=actor or settings.default_actor,
        action="undo_last_scan",
        session=session,
        source_system="Local App",
        result="success",
        details=f"Undid last scan/verification: {label} ({reconciliation_status}).",
        device_type=device_type,
        asset_tag=asset_tag,
        serial_number=serial_number,
    )

    return {"success": True, "message": f"Undid last scan: {label}.", "label": label}
