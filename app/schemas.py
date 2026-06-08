from datetime import datetime

from pydantic import BaseModel


class InventorySessionCreate(BaseModel):
    campus: str
    school_prefix: str | None = None
    room: str | None = None
    cart: str | None = None
    assigned_user: str | None = None
    session_type: str = "Classroom"
    location_mapping_id: int | None = None
    notes: str | None = None


class InventoryItemCreate(BaseModel):
    device_type: str | None = None
    device_role: str | None = None
    asset_tag: str | None = None
    serial_number: str | None = None
    notes: str | None = None


class AuditLogCreate(BaseModel):
    actor: str
    action: str
    device_type: str | None = None
    asset_tag: str | None = None
    serial_number: str | None = None
    source_system: str
    result: str
    details: str | None = None


class InventorySessionRead(BaseModel):
    id: int
    campus: str
    school_prefix: str | None = None
    room: str | None = None
    cart: str | None = None
    assigned_user: str | None = None
    session_type: str
    google_ou_path_display: str | None = None
    google_ou_path_api: str | None = None
    incident_iq_location_id: str | None = None
    incident_iq_location_name: str | None = None
    expected_location_label: str | None = None
    notes: str | None = None
    status: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class InventoryItemRead(BaseModel):
    id: int
    session_id: int
    device_type: str | None = None
    device_role: str | None = None
    asset_tag: str | None = None
    serial_number: str | None = None
    campus: str
    room: str | None = None
    cart: str | None = None
    assigned_user: str | None = None
    assigned_user_email: str | None = None
    assigned_user_id: str | None = None
    status: str | None = None
    notes: str | None = None
    reconciliation_status: str
    matched_expected_item_id: int | None = None
    matched_source_system: str | None = None
    comparison_notes: str | None = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
