class MockIncidentIQConnector:
    """Mock connector for Incident IQ asset lookups."""

    MOCK_BY_LOCATION = {
        "IIQ-KUB-RM14": [
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-kub-r14-1",
                "asset_tag": "10001",
                "serial_number": "CB12345",
                "device_type": "Chromebook",
                "location": "Kuban > Room 14",
                "status": "In Service",
                "assigned_user": "teacher_kes14@district.example",
            },
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-kub-r14-2",
                "asset_tag": "10002",
                "serial_number": "CB12346",
                "device_type": "Chromebook",
                "location": "Kuban > Room 14",
                "status": "In Service",
                "assigned_user": "teacher_kes14@district.example",
            },
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-kub-r14-3",
                "asset_tag": "20001",
                "serial_number": "PH12345",
                "device_type": "Phone",
                "location": "Kuban > Room 14",
                "status": "In Service",
                "assigned_user": None,
            },
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-kub-r14-4",
                "asset_tag": "30001",
                "serial_number": "SP12345",
                "device_type": "Smart Panel",
                "location": "Kuban > Room 14",
                "status": "In Service",
                "assigned_user": None,
            },
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-kub-r14-5",
                "asset_tag": "40001",
                "serial_number": "PC12345",
                "device_type": "Windows PC",
                "location": "Kuban > Room 14",
                "status": "In Service",
                "assigned_user": None,
            },
        ],
        "IIQ-SES-RM31": [
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-ses-r31-1",
                "asset_tag": "11001",
                "serial_number": "SCB12345",
                "device_type": "Chromebook",
                "location": "Sullivan > Room 31",
                "status": "In Service",
                "assigned_user": "teacher_ses31@district.example",
            },
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-ses-r31-2",
                "asset_tag": "11002",
                "serial_number": "SCB12346",
                "device_type": "Chromebook",
                "location": "Sullivan > Room 31",
                "status": "In Service",
                "assigned_user": "teacher_ses31@district.example",
            },
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-ses-r31-3",
                "asset_tag": "21001",
                "serial_number": "SPH12345",
                "device_type": "Phone",
                "location": "Sullivan > Room 31",
                "status": "In Service",
                "assigned_user": None,
            },
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-ses-r31-4",
                "asset_tag": "31001",
                "serial_number": "PROJ12345",
                "device_type": "Projector",
                "location": "Sullivan > Room 31",
                "status": "In Service",
                "assigned_user": None,
            },
            {
                "found": True,
                "source_system": "Incident IQ",
                "asset_id": "iiq-ses-r31-5",
                "asset_tag": "41001",
                "serial_number": "SPC12345",
                "device_type": "Windows PC",
                "location": "Sullivan > Room 31",
                "status": "In Service",
                "assigned_user": None,
            },
        ],
    }

    def list_assets_by_location(self, location_id: str) -> list[dict]:
        return self.MOCK_BY_LOCATION.get(location_id, [])

    def search_asset(self, asset_tag: str | None = None, serial_number: str | None = None) -> dict:
        all_assets: list[dict] = []
        for records in self.MOCK_BY_LOCATION.values():
            all_assets.extend(records)

        for asset in all_assets:
            if asset_tag and asset.get("asset_tag") == asset_tag:
                return asset
            if serial_number and asset.get("serial_number") == serial_number:
                return asset

        return {
            "found": False,
            "source_system": "Incident IQ",
            "asset_id": None,
            "asset_tag": asset_tag,
            "serial_number": serial_number,
            "device_type": None,
            "location": None,
            "status": "NOT_FOUND",
            "assigned_user": None,
        }

    def create_asset(self, *args, **kwargs) -> dict:
        return {
            "enabled": False,
            "message": "Incident IQ create is not enabled in milestone 1.",
        }

    def update_asset(self, *args, **kwargs) -> dict:
        return {
            "enabled": False,
            "message": "Incident IQ update is not enabled in milestone 1.",
        }
