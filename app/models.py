from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class InventorySession(Base):
    __tablename__ = "inventory_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    campus: Mapped[str] = mapped_column(String(100), nullable=False)
    school_prefix: Mapped[str | None] = mapped_column(String(20), nullable=True)
    room: Mapped[str | None] = mapped_column(String(80), nullable=True)
    cart: Mapped[str | None] = mapped_column(String(100), nullable=True)
    assigned_user: Mapped[str | None] = mapped_column(String(150), nullable=True)
    session_type: Mapped[str] = mapped_column(String(30), default="Classroom", nullable=False)
    google_ou_path_display: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_ou_path_api: Mapped[str | None] = mapped_column(String(255), nullable=True)
    incident_iq_location_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    incident_iq_location_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    expected_location_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    location_mapping_id: Mapped[int | None] = mapped_column(ForeignKey("location_mappings.id"), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    items: Mapped[list["InventoryItem"]] = relationship("InventoryItem", back_populates="session", cascade="all, delete-orphan")
    expected_items: Mapped[list["ExpectedInventoryItem"]] = relationship(
        "ExpectedInventoryItem", back_populates="session", cascade="all, delete-orphan"
    )
    pending_actions: Mapped[list["PendingAction"]] = relationship(
        "PendingAction", back_populates="session", cascade="all, delete-orphan"
    )
    location_mapping: Mapped["LocationMapping | None"] = relationship("LocationMapping", back_populates="sessions")


class InventoryItem(Base):
    __tablename__ = "inventory_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("inventory_sessions.id"), nullable=False)
    device_type: Mapped[str] = mapped_column(String(50), nullable=False)
    device_role: Mapped[str | None] = mapped_column(String(50), nullable=True)
    asset_tag: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    serial_number: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    campus: Mapped[str] = mapped_column(String(100), nullable=False)
    room: Mapped[str] = mapped_column(String(50), nullable=False)
    cart: Mapped[str | None] = mapped_column(String(100), nullable=True)
    assigned_user: Mapped[str | None] = mapped_column(String(150), nullable=True)
    assigned_user_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    assigned_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reconciliation_status: Mapped[str] = mapped_column(String(40), default="Unknown - Review", nullable=False)
    matched_expected_item_id: Mapped[int | None] = mapped_column(ForeignKey("expected_inventory_items.id"), nullable=True)
    matched_source_system: Mapped[str | None] = mapped_column(String(50), nullable=True)
    comparison_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    session: Mapped[InventorySession] = relationship("InventorySession", back_populates="items")
    matched_expected_item: Mapped["ExpectedInventoryItem | None"] = relationship("ExpectedInventoryItem", back_populates="matched_items")


class ExpectedInventoryItem(Base):
    __tablename__ = "expected_inventory_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("inventory_sessions.id"), nullable=False)
    source_system: Mapped[str] = mapped_column(String(50), nullable=False)
    device_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    device_role: Mapped[str | None] = mapped_column(String(50), nullable=True)
    asset_tag: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    serial_number: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    external_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    assigned_user: Mapped[str | None] = mapped_column(String(150), nullable=True)
    assigned_user_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    assigned_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    assignment_source: Mapped[str | None] = mapped_column(String(50), nullable=True)
    status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    org_unit_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    raw_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)

    session: Mapped[InventorySession] = relationship("InventorySession", back_populates="expected_items")
    matched_items: Mapped[list[InventoryItem]] = relationship("InventoryItem", back_populates="matched_expected_item")
    pending_actions: Mapped[list["PendingAction"]] = relationship("PendingAction", back_populates="expected_item")


class PendingAction(Base):
    __tablename__ = "pending_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("inventory_sessions.id"), nullable=False, index=True)
    inventory_item_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_items.id"), nullable=True)
    expected_item_id: Mapped[int | None] = mapped_column(ForeignKey("expected_inventory_items.id"), nullable=True)
    action_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_system: Mapped[str] = mapped_column(String(50), nullable=False)
    device_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    asset_tag: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    serial_number: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    current_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    proposed_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="Draft", nullable=False)
    result_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    actor: Mapped[str | None] = mapped_column(String(100), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    session: Mapped[InventorySession] = relationship("InventorySession", back_populates="pending_actions")
    inventory_item: Mapped["InventoryItem | None"] = relationship("InventoryItem")
    expected_item: Mapped["ExpectedInventoryItem | None"] = relationship("ExpectedInventoryItem", back_populates="pending_actions")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    campus: Mapped[str | None] = mapped_column(String(100), nullable=True)
    room: Mapped[str | None] = mapped_column(String(80), nullable=True)
    cart: Mapped[str | None] = mapped_column(String(100), nullable=True)
    device_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    asset_tag: Mapped[str | None] = mapped_column(String(100), nullable=True)
    serial_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_system: Mapped[str] = mapped_column(String(50), nullable=False)
    result: Mapped[str] = mapped_column(String(30), nullable=False)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)


class LocationMapping(Base):
    __tablename__ = "location_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    campus: Mapped[str] = mapped_column(String(100), nullable=False)
    school_prefix: Mapped[str | None] = mapped_column(String(20), nullable=True)
    room: Mapped[str | None] = mapped_column(String(80), nullable=True)
    room_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cart: Mapped[str | None] = mapped_column(String(100), nullable=True)
    cart_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    mapping_type: Mapped[str] = mapped_column(String(30), nullable=False)
    google_ou_path_display: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_ou_path_api: Mapped[str | None] = mapped_column(String(255), nullable=True)
    incident_iq_location_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    incident_iq_location_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    expected_location_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    sessions: Mapped[list[InventorySession]] = relationship("InventorySession", back_populates="location_mapping")
