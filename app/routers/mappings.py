import csv
import io
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import LocationMapping
from app.services.connector_factory import get_incident_iq_connector
from app.services.inventory_service import (
    MAPPING_TYPES,
    create_location_mapping,
    get_location_mapping,
    list_location_mappings,
    toggle_location_mapping_active,
    update_location_mapping,
)

router = APIRouter(prefix="/mappings", tags=["mappings"])

templates = Jinja2Templates(directory="app/templates")


def _redirect(url: str, msg: str, msg_type: str = "success") -> RedirectResponse:
    params = urlencode({"msg": msg, "msg_type": msg_type})
    return RedirectResponse(url=f"{url}?{params}", status_code=303)


def _mapping_payload(
    campus: str,
    school_prefix: str | None,
    room: str | None,
    room_label: str | None,
    cart: str | None,
    cart_label: str | None,
    mapping_type: str,
    google_ou_path_display: str | None,
    google_ou_path_api: str | None,
    incident_iq_location_id: str | None,
    incident_iq_location_name: str | None,
    expected_location_label: str | None,
    is_active: str | None,
    notes: str | None,
) -> dict:
    return {
        "campus": campus.strip(),
        "school_prefix": (school_prefix or "").strip() or None,
        "room": (room or "").strip() or None,
        "room_label": (room_label or "").strip() or None,
        "cart": (cart or "").strip() or None,
        "cart_label": (cart_label or "").strip() or None,
        "mapping_type": mapping_type,
        "google_ou_path_display": (google_ou_path_display or "").strip() or None,
        "google_ou_path_api": (google_ou_path_api or "").strip() or None,
        "incident_iq_location_id": (incident_iq_location_id or "").strip() or None,
        "incident_iq_location_name": (incident_iq_location_name or "").strip() or None,
        "expected_location_label": (expected_location_label or "").strip() or None,
        "is_active": is_active == "on",
        "notes": (notes or "").strip() or None,
    }


def _campus_from_location(location_name: str | None, label: str | None = None) -> str:
    text = f"{location_name or ''} {label or ''}".lower()
    if "sullivan" in text:
        return "Sullivan"
    if "kuban" in text:
        return "Kuban"
    if "hamilton" in text:
        return "Hamilton"
    if "district" in text or "office" in text:
        return "District"
    if location_name:
        return location_name.replace(" Elementary School", "").replace(" School", "").strip()
    return "Unknown"


def _school_prefix_from_campus(campus: str) -> str | None:
    value = (campus or "").lower()
    if value == "sullivan":
        return "SES"
    if value == "kuban":
        return "KES"
    if value == "hamilton":
        return "HES"
    if value == "district":
        return "DO"
    return None


def _room_value(room_name: str | None) -> str | None:
    if not room_name:
        return None
    match = re.search(r"\d+", room_name)
    if match:
        return match.group(0)
    return room_name.strip()


def _existing_mapping_for_room(db: Session, room: dict) -> LocationMapping | None:
    room_id = room.get("room_id")
    if room_id:
        existing = db.query(LocationMapping).filter(LocationMapping.incident_iq_location_id == room_id).first()
        if existing:
            return existing

    campus = _campus_from_location(room.get("location_name"), room.get("label"))
    room_value = _room_value(room.get("room_name"))
    room_label = room.get("room_name")
    query = db.query(LocationMapping).filter(LocationMapping.campus == campus, LocationMapping.mapping_type == "Room OU")
    if room_value:
        existing = query.filter(LocationMapping.room == room_value).first()
        if existing:
            return existing
    if room_label:
        existing = query.filter(LocationMapping.room_label == room_label).first()
        if existing:
            return existing
    return None


def _room_to_mapping_payload(room: dict, existing: LocationMapping | None = None) -> dict:
    campus = _campus_from_location(room.get("location_name"), room.get("label"))
    room_name = room.get("room_name")
    room_value = _room_value(room_name)
    label = room.get("label") or " > ".join([x for x in [room.get("location_name"), room_name] if x])
    notes = "Imported from Incident IQ room sync. incident_iq_location_id stores LocationRoomId for classroom sessions."
    if existing and existing.notes:
        notes = existing.notes

    return {
        "campus": campus,
        "school_prefix": existing.school_prefix if existing and existing.school_prefix else _school_prefix_from_campus(campus),
        "room": room_value,
        "room_label": room_name,
        "cart": existing.cart if existing else None,
        "cart_label": existing.cart_label if existing else None,
        "mapping_type": "Room OU",
        # Preserve Google OU mapping if one already exists. IIQ import should not destroy it.
        "google_ou_path_display": existing.google_ou_path_display if existing else None,
        "google_ou_path_api": existing.google_ou_path_api if existing else None,
        # Existing schema has one IIQ ID field. For classrooms, store LocationRoomId here.
        "incident_iq_location_id": room.get("room_id") or (existing.incident_iq_location_id if existing else None),
        "incident_iq_location_name": label,
        "expected_location_label": label,
        "is_active": True,
        "notes": notes,
    }


def _load_iiq_rooms(include_deleted: bool = False) -> dict:
    connector = get_incident_iq_connector()
    if not hasattr(connector, "list_rooms"):
        return {
            "success": False,
            "rooms": [],
            "message": "The active Incident IQ connector does not support room import.",
        }
    return connector.list_rooms(include_deleted=include_deleted)


@router.get("", response_class=HTMLResponse)
def mapping_list_page(request: Request, db: Session = Depends(get_db)):
    mappings = list_location_mappings(db, include_inactive=True)
    return templates.TemplateResponse(
        "mappings_list.html",
        {
            "request": request,
            "mappings": mappings,
        },
    )


@router.get("/iiq-rooms", response_class=HTMLResponse)
def mapping_iiq_rooms_page(request: Request, db: Session = Depends(get_db)):
    result = _load_iiq_rooms()
    rooms = result.get("rooms", []) if result.get("success") else []
    preview = []
    for room in rooms:
        existing = _existing_mapping_for_room(db, room)
        preview.append(
            {
                "room": room,
                "campus": _campus_from_location(room.get("location_name"), room.get("label")),
                "school_prefix": _school_prefix_from_campus(_campus_from_location(room.get("location_name"), room.get("label"))),
                "room_value": _room_value(room.get("room_name")),
                "existing_mapping": existing,
            }
        )
    return templates.TemplateResponse(
        "iiq_rooms.html",
        {
            "request": request,
            "result": result,
            "preview": preview,
        },
    )


@router.post("/import-iiq-rooms", response_class=HTMLResponse)
def mapping_import_iiq_rooms_action(db: Session = Depends(get_db)):
    result = _load_iiq_rooms()
    if not result.get("success"):
        return _redirect("/mappings", f"IIQ room import failed: {result.get('message') or result.get('error') or 'Unknown error'}", "danger")

    created = 0
    updated = 0
    skipped = 0
    for room in result.get("rooms", []):
        if not room.get("room_id") and not room.get("room_name"):
            skipped += 1
            continue
        existing = _existing_mapping_for_room(db, room)
        payload = _room_to_mapping_payload(room, existing=existing)
        if existing:
            update_location_mapping(db, existing, payload)
            updated += 1
        else:
            db.add(LocationMapping(**payload))
            created += 1
    db.commit()
    return _redirect("/mappings", f"IIQ room sync complete. Created {created}, updated {updated}, skipped {skipped}.")


@router.post("/import-csv", response_class=HTMLResponse)
async def mapping_import_csv_action(
    csv_file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    content = await csv_file.read()
    text = content.decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    count = 0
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
        if not row_data["campus"]:
            continue
        db.add(LocationMapping(**row_data))
        count += 1
    db.commit()
    return _redirect("/mappings", f"Imported {count} mapping(s) from CSV.")


@router.get("/new", response_class=HTMLResponse)
def mapping_new_page(request: Request):
    return templates.TemplateResponse(
        "mapping_form.html",
        {
            "request": request,
            "mapping": None,
            "mapping_types": MAPPING_TYPES,
            "form_action": "/mappings",
            "form_title": "New Location Mapping",
        },
    )


@router.post("", response_class=HTMLResponse)
def mapping_create_action(
    campus: str = Form(...),
    school_prefix: str | None = Form(default=None),
    room: str | None = Form(default=None),
    room_label: str | None = Form(default=None),
    cart: str | None = Form(default=None),
    cart_label: str | None = Form(default=None),
    mapping_type: str = Form(...),
    google_ou_path_display: str | None = Form(default=None),
    google_ou_path_api: str | None = Form(default=None),
    incident_iq_location_id: str | None = Form(default=None),
    incident_iq_location_name: str | None = Form(default=None),
    expected_location_label: str | None = Form(default=None),
    is_active: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    payload = _mapping_payload(
        campus=campus,
        school_prefix=school_prefix,
        room=room,
        room_label=room_label,
        cart=cart,
        cart_label=cart_label,
        mapping_type=mapping_type,
        google_ou_path_display=google_ou_path_display,
        google_ou_path_api=google_ou_path_api,
        incident_iq_location_id=incident_iq_location_id,
        incident_iq_location_name=incident_iq_location_name,
        expected_location_label=expected_location_label,
        is_active=is_active,
        notes=notes,
    )
    create_location_mapping(db, payload)
    return _redirect("/mappings", "Mapping created successfully.")


@router.get("/{mapping_id}/edit", response_class=HTMLResponse)
def mapping_edit_page(mapping_id: int, request: Request, db: Session = Depends(get_db)):
    mapping = get_location_mapping(db, mapping_id)
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")

    return templates.TemplateResponse(
        "mapping_form.html",
        {
            "request": request,
            "mapping": mapping,
            "mapping_types": MAPPING_TYPES,
            "form_action": f"/mappings/{mapping.id}",
            "form_title": f"Edit Mapping #{mapping.id}",
        },
    )


@router.post("/{mapping_id}", response_class=HTMLResponse)
def mapping_update_action(
    mapping_id: int,
    campus: str = Form(...),
    school_prefix: str | None = Form(default=None),
    room: str | None = Form(default=None),
    room_label: str | None = Form(default=None),
    cart: str | None = Form(default=None),
    cart_label: str | None = Form(default=None),
    mapping_type: str = Form(...),
    google_ou_path_display: str | None = Form(default=None),
    google_ou_path_api: str | None = Form(default=None),
    incident_iq_location_id: str | None = Form(default=None),
    incident_iq_location_name: str | None = Form(default=None),
    expected_location_label: str | None = Form(default=None),
    is_active: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    mapping = get_location_mapping(db, mapping_id)
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")

    payload = _mapping_payload(
        campus=campus,
        school_prefix=school_prefix,
        room=room,
        room_label=room_label,
        cart=cart,
        cart_label=cart_label,
        mapping_type=mapping_type,
        google_ou_path_display=google_ou_path_display,
        google_ou_path_api=google_ou_path_api,
        incident_iq_location_id=incident_iq_location_id,
        incident_iq_location_name=incident_iq_location_name,
        expected_location_label=expected_location_label,
        is_active=is_active,
        notes=notes,
    )
    update_location_mapping(db, mapping, payload)
    return _redirect("/mappings", f"Mapping #{mapping_id} updated.")


@router.post("/{mapping_id}/toggle-active", response_class=HTMLResponse)
def mapping_toggle_active_action(mapping_id: int, db: Session = Depends(get_db)):
    mapping = get_location_mapping(db, mapping_id)
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")

    toggle_location_mapping_active(db, mapping)
    state = "activated" if mapping.is_active else "deactivated"
    return _redirect("/mappings", f"Mapping #{mapping_id} {state}.")


@router.get("/{mapping_id}", response_class=HTMLResponse)
def mapping_detail_page(mapping_id: int, request: Request, db: Session = Depends(get_db)):
    mapping = get_location_mapping(db, mapping_id)
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    return templates.TemplateResponse(
        "mapping_detail.html",
        {"request": request, "mapping": mapping},
    )
