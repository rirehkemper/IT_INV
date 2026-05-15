# School District Inventory App

Internal inventory web app for district classroom, cart, storage, and audit workflows.

## Tech Stack
- Python 3.11+
- FastAPI
- Jinja2 templates
- Bootstrap 5
- SQLite
- SQLAlchemy ORM
- python-dotenv
- uvicorn

## Workflow Summary
1. Technician starts a session and chooses campus, session type, room/cart.
2. App resolves that location against LocationMapping records.
3. If mapped, app preloads expected inventory from:
   - Mock Google Admin OU inventory (Chromebooks)
   - Mock Incident IQ location inventory (all supported asset types)
   - Local mapping context row
4. Technician scans devices physically present.
5. App reconciles expected vs scanned with statuses such as Present - Matched, Missing - Expected, Present - Unexpected, and Review statuses.

## Location Mapping Behavior
- Mapping is data-driven via LocationMapping records.
- The app does not assume a single OU naming format.
- Room-based and cart-based Google OUs are both supported.
- If multiple mappings match, a selection screen is shown.
- If no mapping matches, session is created as Unmapped - Review and external preload is skipped.

## Mock Connector Behavior
- MockGoogleAdminConnector
  - list_chromeos_devices_by_ou(org_unit_path_api)
  - search_chromeos_device(asset_tag, serial_number)
- MockIncidentIQConnector
  - list_assets_by_location(location_id)
  - search_asset(asset_tag, serial_number)

No real API calls are executed in this milestone.

## Setup
1. Create and activate a virtual environment.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Copy environment template:
   ```bash
   copy .env.example .env
   ```
4. Start app:
   ```bash
   py -m uvicorn app.main:app --reload
   ```
5. Open browser:
   - http://127.0.0.1:8000

## Seed Mapping Data From CSV
The app auto-seeds default mappings on first startup if the mapping table is empty.

To load mappings from CSV manually:
```bash
py -m app.scripts.seed_location_mappings --csv sample_location_mappings.csv
```

Expected CSV columns:
- campus
- school_prefix
- room
- room_label
- cart
- cart_label
- mapping_type
- google_ou_path_display
- google_ou_path_api
- incident_iq_location_id
- incident_iq_location_name
- expected_location_label
- is_active
- notes

## Notes
- Real Google Admin and Incident IQ updates are intentionally disabled.
- OU creation, OU moves, and asset create/update operations are not enabled yet.
- Use mock/sample records only for development and testing.
- On startup, if an older local SQLite schema is detected, the app rebuilds tables for compatibility with this mapping/reconciliation milestone.
