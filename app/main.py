from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect

from app.config import get_settings
from app.database import Base, engine
from app.routers import audit, dashboard, devices, sessions
from app.services.inventory_service import seed_default_location_mappings
from app.database import SessionLocal

settings = get_settings()

app = FastAPI(title=settings.app_name, debug=settings.debug)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(dashboard.router)
app.include_router(sessions.router)
app.include_router(devices.router)
app.include_router(audit.router)


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(bind=engine)

    # Dev-safe compatibility check: recreate schema when old milestone tables are detected.
    inspector = inspect(engine)
    if "inventory_sessions" in inspector.get_table_names():
        session_columns = {col["name"] for col in inspector.get_columns("inventory_sessions")}
        required_columns = {
            "session_type",
            "school_prefix",
            "google_ou_path_api",
            "incident_iq_location_id",
            "location_mapping_id",
        }
        if not required_columns.issubset(session_columns):
            Base.metadata.drop_all(bind=engine)
            Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        seed_default_location_mappings(db)
    finally:
        db.close()
