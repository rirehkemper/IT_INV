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

## Setup
1. Create and activate a virtual environment:
   ```
   py -m venv .venv
   .venv\Scripts\activate
   ```
2. Install dependencies:
   ```
   pip install -r requirements.txt
   ```
3. Copy environment template:
   ```
   copy .env.example .env
   ```
4. Start app from the `inventory_app` folder:
   ```
   py -m uvicorn app.main:app --reload
   ```
5. Open browser: http://127.0.0.1:8000

### Environment Flags
The app is safe by default. Keep these values in `.env` unless you are explicitly testing integration plumbing:

```
ENABLE_REAL_GOOGLE_READS=false
ENABLE_REAL_IIQ_READS=false
ENABLE_LIVE_GOOGLE_UPDATES=false
ENABLE_LIVE_IIQ_UPDATES=false
```

- `ENABLE_REAL_GOOGLE_READS` and `ENABLE_REAL_IIQ_READS` switch connector selection to real read-only connector skeletons.
- `ENABLE_LIVE_GOOGLE_UPDATES` and `ENABLE_LIVE_IIQ_UPDATES` control write/update safety gates.
- Live update behavior is not implemented in this milestone and remains blocked by default.

Use `/admin/api-status` to verify flag state and config readiness.

---

## Current Workflow

### 1. Session Creation
- Navigate to **Start Session** in the navbar.
- Choose a campus, session type (Classroom, Cart, Storage, Repair, Audit), and optionally a room or cart.
- The app looks up a matching **LocationMapping** record.
  - If exactly one match: session is created immediately (status: **Open**).
  - If multiple matches: a mapping selection screen is shown.
  - If no match: session is created as **Unmapped - Review** and expected inventory is not preloaded.

### 2. How Mappings Work
- **LocationMapping** records connect a campus/room/cart to Google Admin OU paths and Incident IQ location IDs.
- Managed at `/mappings` (list, add, edit, activate/deactivate, CSV import).
- Mapping types: Room OU, Cart OU, Storage OU, Repair OU, Holding Pattern OU.
- 10 default mappings are seeded automatically on first startup if the table is empty.
- Additional mappings can be loaded from a CSV file via the UI or the CLI seed script.

### 3. Expected Inventory Preload
- When a mapped session is created, the app immediately preloads expected inventory from:
  - **Mock Google Admin** — queries by `google_ou_path_api` to get Chromebook records.
  - **Mock Incident IQ** — queries by `incident_iq_location_id` to get all asset records.
  - A **Local Mapping** context row (represents the mapping itself).
- To refresh expected inventory after creation, use the **Refresh Expected Inventory** button on the session detail page.
- A flash message confirms how many records were loaded from each source.
- Old expected inventory is always deleted before new records are loaded (no duplicates).

### 4. Scanning Devices
- On the session detail page, enter a device's asset tag and/or serial number using the scan form.
- The app compares the scanned device against expected inventory:
  - **Present - Matched**: serial or asset tag found in expected inventory with full agreement.
  - **Mismatch - Review**: serial matches but asset tag differs, or vice versa.
  - **Present - Unexpected**: device found via fallback search but not in expected inventory for this location.
  - **Unknown - Review**: not found in expected inventory or fallback search.
  - **Duplicate - Review**: same serial or asset tag already scanned in this session.
- A full comparison view is shown after each scan.
- Sessions with status **Completed** do not accept new scans. Click **Reopen Session** first.

### 5. Session Statuses
| Status | Meaning |
|---|---|
| Open | Active; scans are accepted. |
| Reconciled | Reconcile Session was run; summary is accurate. |
| Completed | Marked complete; no new scans allowed. |
| Unmapped - Review | No mapping found at creation; expected inventory not loaded. |
| Error | Session encountered an error condition. |

### 6. Reconcile Session
- Click **Reconcile Session** to compute an accurate reconciliation summary.
- Session status changes to **Reconciled**.
- Summary counts: Expected, Scanned, Present-Matched, Missing-Expected, Present-Unexpected, Mismatch-Review, Duplicate-Review, Total Review Needed.

### 7. Mark Session Complete / Reopen
- **Mark Session Complete** sets status to **Completed** and blocks new scans.
- **Reopen Session** sets status back to **Open** (visible only on completed sessions).

### 8. Room Inventory Report
- Click **View Report** on the session detail page.
- Shows: session metadata, location mapping details, reconciliation summary, missing devices, unexpected devices, mismatches, duplicate scans, full expected and scanned tables.
- Includes a **Print Report** button (print-optimized CSS).
- URL: `/sessions/{session_id}/report`

### 9. CSV Export
- **Export CSV** dropdown on the session detail page:
  - **Scanned Inventory**: all scanned items with session metadata fields.
  - **Expected Inventory**: all expected items loaded from mock connectors.
  - **Reconciliation Report**: expected vs scanned side-by-side with scan state.
- URLs:
  - `/sessions/{id}/export/scanned`
  - `/sessions/{id}/export/expected`
  - `/sessions/{id}/export/reconciliation`

### 10. Audit Log
- All key actions are logged to the audit log (`/audit`).
- Logged actions: expected inventory preload, fallback searches, duplicate scans, reconcile, complete, reopen.

---

## Location Mapping Management

- Navigate to **Mappings** in the navbar.
- View all mappings (active and inactive) with type badges.
- Click **View** to see full mapping details.
- Click **Edit** to modify a mapping.
- Click **Deactivate** / **Activate** to toggle active state.
- Click **Import CSV** to import mappings from a CSV file (records are appended, not replaced).

### CSV Format
Expected columns:
```
campus, school_prefix, room, room_label, cart, cart_label, mapping_type,
google_ou_path_display, google_ou_path_api, incident_iq_location_id,
incident_iq_location_name, expected_location_label, is_active, notes
```

To load from CSV via CLI:
```
py -m app.scripts.seed_location_mappings --csv sample_location_mappings.csv
```

---

## Reset Demo Data

To reset the SQLite database to a clean state with default mappings:
```
py -m app.scripts.reset_demo_data
```

To also create one sample session with preloaded expected inventory:
```
py -m app.scripts.reset_demo_data --with-session
```

This will:
1. Drop and recreate all SQLite tables.
2. Reload the 10 default location mappings.
3. Optionally create a demo session for Kuban / Room 14 with expected inventory preloaded.

---

## Mock Connector Behavior

### MockGoogleAdminConnector
- `list_chromeos_devices_by_ou(org_unit_path_api)` — returns Chromebook records for known mock OUs.
- `search_chromeos_device(asset_tag, serial_number)` — fallback per-device lookup.
- `update_chromeos_device_metadata(...)` — mock-only response for staged action execution.
- `move_chromeos_device_to_ou(...)` — mock-only response for staged action execution.

### MockIncidentIQConnector
- `list_assets_by_location(location_id)` — returns all asset records for known mock locations.
- `search_asset(asset_tag, serial_number)` — fallback per-asset lookup.
- `create_asset(...)` — mock-only response for staged action execution.
- `update_asset(...)` — mock-only response for staged action execution.

No real API calls are executed.

---

## Real API Read-Only Preparation

Connector factory behavior:
- Google: `MockGoogleAdminConnector` when `ENABLE_REAL_GOOGLE_READS=false`; `RealGoogleAdminConnector` when `true`.
- Incident IQ: `MockIncidentIQConnector` when `ENABLE_REAL_IIQ_READS=false`; `RealIncidentIQConnector` when `true`.

Real connector skeletons are intentionally safe:
- Read methods are stubs for future implementation.
- Write methods return safe disabled/not-implemented responses unless live update flags are enabled.
- No live write/update/create/move endpoint calls are implemented in this milestone.

Required `.env` placeholders for future integration:

```
GOOGLE_CUSTOMER_ID=my_customer
GOOGLE_DELEGATED_ADMIN_EMAIL=
GOOGLE_SERVICE_ACCOUNT_FILE=
GOOGLE_READONLY_SCOPE=https://www.googleapis.com/auth/admin.directory.device.chromeos.readonly

IIQ_BASE_URL=
IIQ_API_TOKEN=
```

Security notes:
- Never commit `.env`.
- Never commit service account JSON files.
- Never store API tokens in the database.
- Do not log secrets.

---

## Enabling Real Incident IQ Read-Only Mode

### Prerequisites
- Incident IQ tenant API access with read-only credentials.
- Knowledge of your IIQ API base URL and available endpoints.
- A valid IIQ API token for authentication.

### Configuration Steps

1. **Get IIQ API Details**
   - Contact your IIQ admin for API endpoint paths and authentication scheme.
   - Common defaults (may vary by tenant):
     - Base URL: `https://api.incident-iq.com` (or your tenant URL)
     - Asset Search: `/api/v1.0/assets`
     - Assets by Location: `/api/v1.0/assets`
     - Location Filter Parameter: `locationId`
     - Auth Header: `Authorization`
     - Auth Scheme: `Bearer`

2. **Update `.env`**
   ```
   ENABLE_REAL_IIQ_READS=true
   IIQ_BASE_URL=https://api.incident-iq.com
   IIQ_API_TOKEN=your-token-here
   IIQ_AUTH_HEADER=Authorization
   IIQ_AUTH_SCHEME=Bearer
   IIQ_ASSET_SEARCH_PATH=/api/v1.0/assets
   IIQ_ASSETS_BY_LOCATION_PATH=/api/v1.0/assets
   IIQ_LOCATION_QUERY_PARAM=locationId
   IIQ_REQUEST_TIMEOUT_SECONDS=30
   ```

3. **Restart the App**
   ```
   # Stop the running app (Ctrl+C)
   # Restart:
   py -m uvicorn app.main:app --reload
   ```

4. **Verify Configuration**
   - Navigate to `http://127.0.0.1:8000/admin/api-status`
   - Check that "IIQ real reads enabled?" shows **Yes**
   - Check that "Base URL configured?" and "Token configured?" both show **Yes**

### Testing Real IIQ Integration

Use the test page at `/admin/iiq-test` to safely verify API connectivity:

1. **Test Connection**
   - Click **Test Connection** button.
   - Shows HTTP status code if successful, or error message if configuration is missing/invalid.

2. **Search Asset**
   - Enter an asset tag or serial number.
   - Shows normalized asset details if found, or "Not Found" if not.

3. **List Assets by Location**
   - Enter a location ID (e.g., `IIQ-KUB-RM14`).
   - Shows all assets in that location with details.

All test operations are **read-only** and safe to run repeatedly.

### Session Preload with Real IIQ

When `ENABLE_REAL_IIQ_READS=true`:
- Sessions created with an `incident_iq_location_id` mapping will automatically fetch real assets from Incident IQ.
- Expected inventory rows include real assigned user data.
- If the real API call fails (network error, auth failure, etc.):
  - The session page **will not crash**.
  - A Bootstrap alert shows the error at the top of the expected inventory section.
  - Available data (Google, mock, local) is still shown.
  - The error is logged to the audit log.
  - You can retry by clicking **Refresh Expected Inventory**.

### Safety Guarantees

- **No writes.** The real connector only implements read methods.
- **No live updates.** Create/update/move actions remain mock-only and will not call real IIQ endpoints.
- **Configurable endpoints.** Adapt to any IIQ tenant by updating `.env` paths.
- **Defensive response parsing.** Unknown field names in IIQ responses don't crash the app.
- **No token logging.** Auth headers are never written to logs or audit trail.
- **Gradual migration.** Keep `ENABLE_REAL_IIQ_READS=false` in `.env` to stay on mock mode if needed.

### Troubleshooting

**"IIQ configuration incomplete: Missing IIQ_BASE_URL"**
- Check `.env` file has `IIQ_BASE_URL` set to a non-empty value.
- Restart the app.

**"IIQ API returned 401"**
- Token may be expired or invalid.
- Verify the token with your IIQ admin.

**"IIQ API request timed out"**
- Network issue or endpoint unreachable.
- Check IIQ base URL and network connectivity.
- Try increasing `IIQ_REQUEST_TIMEOUT_SECONDS` in `.env`.

**"Response not JSON"**
- IIQ endpoint path may be incorrect for your tenant.
- Contact IIQ admin to verify endpoint paths match your API docs.
- Check `/admin/iiq-test` page to see raw response.

---

## Known Limitations

- **Read-only real connectors are implemented for Incident IQ.** Real Google Admin read calls are not yet implemented.
- **No live update/create/move actions.** Staged action execution remains mock-only.
- **No authentication.** This is an internal dev tool; add auth before any production deployment.
- **SQLite only.** Not suitable for multi-user concurrent access without migration to PostgreSQL.
- The startup schema compatibility check auto-drops and recreates tables when an old schema is detected. This is intentional for development only — do not use in production.

