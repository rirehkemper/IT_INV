from pathlib import Path

from app.config import get_settings


class RealGoogleAdminConnector:
    """Skeleton connector for future Google Admin read-only integration.

    TODO:
    - Configure service account credentials from GOOGLE_SERVICE_ACCOUNT_FILE.
    - Configure domain-wide delegation using GOOGLE_DELEGATED_ADMIN_EMAIL.
    - Build Directory API ChromeOS client with GOOGLE_READONLY_SCOPE.
    """

    def __init__(self) -> None:
        self.settings = get_settings()

    def _validate_read_config(self) -> tuple[bool, str | None]:
        customer_id = self.settings.google_customer_id or self.settings.google_admin_customer_id
        if not customer_id:
            return False, "Missing GOOGLE_CUSTOMER_ID"
        if not self.settings.google_delegated_admin_email:
            return False, "Missing GOOGLE_DELEGATED_ADMIN_EMAIL"
        if not self.settings.google_service_account_file:
            return False, "Missing GOOGLE_SERVICE_ACCOUNT_FILE"
        service_account_file = Path(self.settings.google_service_account_file)
        if not service_account_file.exists():
            return False, "GOOGLE_SERVICE_ACCOUNT_FILE path does not exist"
        return True, None

    def list_chromeos_devices_by_ou(self, org_unit_path_api: str, include_children: bool = False) -> list[dict]:
        is_valid, error = self._validate_read_config()
        if not is_valid:
            raise RuntimeError(f"Google read configuration is incomplete: {error}")

        # Read-only stub. Real API listing is intentionally not implemented in this milestone.
        return []

    def search_chromeos_device(self, asset_tag: str | None = None, serial_number: str | None = None) -> dict:
        is_valid, error = self._validate_read_config()
        if not is_valid:
            raise RuntimeError(f"Google read configuration is incomplete: {error}")

        # Read-only stub. Real API search is intentionally not implemented in this milestone.
        return {
            "found": False,
            "source_system": "Google Admin",
            "device_id": None,
            "serial_number": serial_number,
            "annotated_asset_id": asset_tag,
            "annotated_location": None,
            "annotated_user": None,
            "notes": None,
            "org_unit_path": None,
            "status": "NOT_IMPLEMENTED",
        }

    def update_chromeos_device_metadata(
        self,
        device_id: str | None = None,
        serial_number: str | None = None,
        annotated_asset_id: str | None = None,
        annotated_location: str | None = None,
        annotated_user: str | None = None,
        notes: str | None = None,
    ) -> dict:
        if not self.settings.enable_live_google_updates:
            return {
                "success": False,
                "mock": False,
                "message": "Live Google updates are disabled by configuration.",
            }
        return {
            "success": False,
            "mock": False,
            "message": "Live Google updates are not implemented in this milestone.",
        }

    def move_chromeos_device_to_ou(
        self,
        device_id: str | None = None,
        serial_number: str | None = None,
        org_unit_path: str | None = None,
    ) -> dict:
        if not self.settings.enable_live_google_updates:
            return {
                "success": False,
                "mock": False,
                "message": "Live Google updates are disabled by configuration.",
            }
        return {
            "success": False,
            "mock": False,
            "message": "Live Google updates are not implemented in this milestone.",
        }
