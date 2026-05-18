from pathlib import Path

from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader, TemplateSyntaxError

from app.database import SessionLocal
from app.main import app
from app.models import InventorySession
from app.schemas import InventorySessionCreate
from app.services.inventory_service import create_session, find_location_mapping


def compile_all_templates() -> None:
    templates_dir = Path("app/templates")
    env = Environment(loader=FileSystemLoader(str(templates_dir)))

    for template_path in templates_dir.glob("*.html"):
        try:
            env.get_template(template_path.name)
        except TemplateSyntaxError as exc:
            raise RuntimeError(f"Template syntax failed for {template_path}: {exc}") from exc


def ensure_session_2_exists() -> None:
    db = SessionLocal()
    try:
        existing = db.query(InventorySession).filter(InventorySession.id == 2).first()
        if existing:
            return

        # Create up to two sessions so /sessions/2 can be rendered in a clean DB.
        while db.query(InventorySession).count() < 2:
            matches = find_location_mapping(db, campus="Kuban", session_type="Classroom", room="14", cart=None)
            payload = InventorySessionCreate(
                campus="Kuban",
                school_prefix="KES",
                session_type="Classroom",
                room="14",
                cart=None,
                assigned_user="smoke-test",
                location_mapping_id=matches[0].id if matches else None,
                notes="Template render smoke test session",
            )
            create_session(db, payload)
            db.expire_all()
    finally:
        db.close()


def smoke_routes() -> None:
    client = TestClient(app)
    routes = ["/sessions/2", "/dashboard", "/mappings", "/audit"]
    for route in routes:
        response = client.get(route)
        if response.status_code >= 500:
            raise RuntimeError(f"Route {route} failed with status {response.status_code}")
        print(f"{route}: {response.status_code}")


def main() -> None:
    compile_all_templates()
    ensure_session_2_exists()
    smoke_routes()
    print("Template render smoke test passed.")


if __name__ == "__main__":
    main()
