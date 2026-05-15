import argparse

from app.database import SessionLocal
from app.services.inventory_service import seed_location_mappings_from_csv


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed location mappings from CSV")
    parser.add_argument(
        "--csv",
        default="sample_location_mappings.csv",
        help="Path to mapping CSV file",
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        count = seed_location_mappings_from_csv(db, args.csv)
    finally:
        db.close()

    print(f"Loaded {count} location mappings from {args.csv}")


if __name__ == "__main__":
    main()
