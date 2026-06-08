"""
reset_demo_data.py
------------------
Development utility to reset the SQLite database to a clean demo state.

Usage:
    py -m app.scripts.reset_demo_data
    py -m app.scripts.reset_demo_data --with-session

Options:
    --with-session    Also create one sample session with preloaded expected inventory.
    --help            Show this help message.
"""

import argparse
import sys
import os

# Ensure the project root is on sys.path when run as a module from inventory_app/
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from app.database import Base, engine, SessionLocal
from app.models import (
    AuditLog,
    ExpectedInventoryItem,
    InventoryItem,
    InventorySession,
    LocationMapping,
)
from app.services.inventory_service import (
    create_session,
    preload_expected_inventory,
    seed_default_location_mappings,
)
from app.schemas import InventorySessionCreate


def reset_data(with_session: bool = False) -> None:
    print("Resetting demo data...")

    # Drop and recreate all tables
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    print("  Tables cleared and recreated.")

    db = SessionLocal()
    try:
        # Reload default location mappings
        seed_default_location_mappings(db)
        mapping_count = db.query(LocationMapping).count()
        print(f"  Seeded {mapping_count} default location mappings.")

        if with_session:
            # Create one sample session for Kuban / Room 14
            payload = InventorySessionCreate(
                campus="Kuban",
                school_prefix="KES",
                session_type="Classroom",
                room="Room 14",
                cart=None,
                assigned_user="Demo Technician",
                location_mapping_id=None,
                notes="Auto-created demo session for testing.",
            )
            # Find the mapping
            from app.services.inventory_service import find_location_mapping
            matches = find_location_mapping(db, campus="Kuban", session_type="Classroom", room="Room 14", cart=None)
            if matches:
                payload.location_mapping_id = matches[0].id

            session = create_session(db, payload)
            print(f"  Created demo session #{session.id} (status: {session.status}).")

            # Preload is called inside create_session; show counts
            exp_count = db.query(ExpectedInventoryItem).filter(
                ExpectedInventoryItem.session_id == session.id
            ).count()
            print(f"  Expected inventory preloaded: {exp_count} items.")

        print("Demo data reset complete.")
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Reset the Inventory App SQLite database to a clean demo state."
    )
    parser.add_argument(
        "--with-session",
        action="store_true",
        help="Also create a sample session with preloaded expected inventory.",
    )
    args = parser.parse_args()
    reset_data(with_session=args.with_session)


if __name__ == "__main__":
    main()
