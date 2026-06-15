from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect

from app.config import get_settings
from app.database import Base, engine
from app.routers import actions, admin, audit, dashboard, devices, export_center, mappings, sessions
from app.services.inventory_service import seed_default_location_mappings
from app.database import SessionLocal

settings = get_settings()

app = FastAPI(title=settings.app_name, debug=settings.debug)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(dashboard.router)
app.include_router(sessions.router)
app.include_router(devices.router)
app.include_router(export_center.router)
app.include_router(actions.router)
app.include_router(admin.router)
app.include_router(audit.router)
app.include_router(mappings.router)


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(bind=engine)

    # Dev-safe compatibility check: recreate schema when old milestone tables are detected.
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    needs_schema_reset = False

    if "inventory_sessions" in table_names:
        session_columns = {col["name"] for col in inspector.get_columns("inventory_sessions")}
        required_columns = {
            "session_type",
            "school_prefix",
            "google_ou_path_api",
            "incident_iq_location_id",
            "location_mapping_id",
        }
        if not required_columns.issubset(session_columns):
            needs_schema_reset = True

    if "expected_inventory_items" in table_names:
        expected_columns = {col["name"] for col in inspector.get_columns("expected_inventory_items")}
        required_expected_columns = {"assigned_user_email", "assigned_user_id", "assignment_source"}
        if not required_expected_columns.issubset(expected_columns):
            needs_schema_reset = True

    if "inventory_items" in table_names:
        item_columns = {col["name"] for col in inspector.get_columns("inventory_items")}
        required_item_columns = {"assigned_user_email", "assigned_user_id"}
        if not required_item_columns.issubset(item_columns):
            needs_schema_reset = True

    if needs_schema_reset:
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        inspector = inspect(engine)
        table_names = set(inspector.get_table_names())

    if "pending_actions" not in table_names:
        Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        seed_default_location_mappings(db)
    finally:
        db.close()
