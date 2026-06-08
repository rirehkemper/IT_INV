class MockGoogleAdminConnector:
    """Mock connector for ChromeOS inventory lookups."""

    MOCK_BY_OU = {
        "/MSDAZ.NET/Kuban/KES Chromebook Carts/KES - Room 14": [
            {
                "found": True,
                "source_system": "Google Admin",
                "device_id": "ga-kub-r14-1",
                "serial_number": "CB12345",
                "annotated_asset_id": "10001",
                "annotated_location": "Kuban - Room 14",
                "annotated_user": "teacher_kes14@district.example",
                "notes": "Mock record",
                "org_unit_path": "/MSDAZ.NET/Kuban/KES Chromebook Carts/KES - Room 14",
                "status": "ACTIVE",
            },
            {
                "found": True,
                "source_system": "Google Admin",
                "device_id": "ga-kub-r14-2",
                "serial_number": "CB12346",
                "annotated_asset_id": "10002",
                "annotated_location": "Kuban - Room 14",
                "annotated_user": "teacher_kes14@district.example",
                "notes": "Mock record",
                "org_unit_path": "/MSDAZ.NET/Kuban/KES Chromebook Carts/KES - Room 14",
                "status": "ACTIVE",
            },
            {
                "found": True,
                "source_system": "Google Admin",
                "device_id": "ga-kub-r14-3",
                "serial_number": "CB12347",
                "annotated_asset_id": "10003",
                "annotated_location": "Kuban - Room 14",
                "annotated_user": "teacher_kes14@district.example",
                "notes": "Mock record",
                "org_unit_path": "/MSDAZ.NET/Kuban/KES Chromebook Carts/KES - Room 14",
                "status": "ACTIVE",
            },
        ],
        "/MSDAZ.NET/Sullivan/SES ChromeBook Carts/Cart014-22": [
            {
                "found": True,
                "source_system": "Google Admin",
                "device_id": "ga-sul-cart014-1",
                "serial_number": "SCB12345",
                "annotated_asset_id": "11001",
                "annotated_location": "Sullivan - Room 31",
                "annotated_user": "teacher_ses31@district.example",
                "notes": "Mock record",
                "org_unit_path": "/MSDAZ.NET/Sullivan/SES ChromeBook Carts/Cart014-22",
                "status": "ACTIVE",
            },
            {
                "found": True,
                "source_system": "Google Admin",
                "device_id": "ga-sul-cart014-2",
                "serial_number": "SCB12346",
                "annotated_asset_id": "11002",
                "annotated_location": "Sullivan - Room 31",
                "annotated_user": "teacher_ses31@district.example",
                "notes": "Mock record",
                "org_unit_path": "/MSDAZ.NET/Sullivan/SES ChromeBook Carts/Cart014-22",
                "status": "ACTIVE",
            },
            {
                "found": True,
                "source_system": "Google Admin",
                "device_id": "ga-sul-cart014-3",
                "serial_number": "SCB12347",
                "annotated_asset_id": "11003",
                "annotated_location": "Sullivan - Room 31",
                "annotated_user": "teacher_ses31@district.example",
                "notes": "Mock record",
                "org_unit_path": "/MSDAZ.NET/Sullivan/SES ChromeBook Carts/Cart014-22",
                "status": "ACTIVE",
            },
        ],
    }

    def list_chromeos_devices_by_ou(self, org_unit_path_api: str, include_children: bool = False) -> list[dict]:
        devices = self.MOCK_BY_OU.get(org_unit_path_api, [])
        if include_children:
            return devices
        return [item for item in devices if item.get("org_unit_path") == org_unit_path_api]

    def search_chromeos_device(self, asset_tag: str | None = None, serial_number: str | None = None) -> dict:
        all_devices: list[dict] = []
        for records in self.MOCK_BY_OU.values():
            all_devices.extend(records)

        for device in all_devices:
            if serial_number and device.get("serial_number") == serial_number:
                return device
            if asset_tag and device.get("annotated_asset_id") == asset_tag:
                return device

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
            "status": "NOT_FOUND",
        }

    def update_chromeos_device(self, *args, **kwargs) -> dict:
        return {
            "enabled": False,
            "message": "Google Admin update is not enabled in milestone 1.",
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
        return {
            "success": True,
            "mock": True,
            "message": "Mock Google update completed",
            "device_id": device_id,
            "serial_number": serial_number,
            "annotated_asset_id": annotated_asset_id,
            "annotated_location": annotated_location,
            "annotated_user": annotated_user,
            "notes": notes,
        }

    def move_chromeos_device_to_ou(
        self,
        device_id: str | None = None,
        serial_number: str | None = None,
        org_unit_path: str | None = None,
    ) -> dict:
        return {
            "success": True,
            "mock": True,
            "message": "Mock Google update completed",
            "device_id": device_id,
            "serial_number": serial_number,
            "org_unit_path": org_unit_path,
        }
