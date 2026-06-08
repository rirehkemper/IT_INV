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
                "assigned_user": "Student One",
                "assigned_user_email": "student.one@example.local",
                "assigned_user_id": "stu-001",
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
                "assigned_user": "Student Two",
                "assigned_user_email": "student.two@example.local",
                "assigned_user_id": "stu-002",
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
                "assigned_user": "Room 14",
                "assigned_user_email": None,
                "assigned_user_id": "room-kuban-14",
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
                "assigned_user": "Room 14",
                "assigned_user_email": None,
                "assigned_user_id": "room-kuban-14",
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
                "assigned_user": "Teacher KES14",
                "assigned_user_email": "teacher.kes14@example.local",
                "assigned_user_id": "staff-kes14",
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
                "assigned_user": "Student Three",
                "assigned_user_email": "student.three@example.local",
                "assigned_user_id": "stu-101",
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
                "assigned_user": "Student Four",
                "assigned_user_email": "student.four@example.local",
                "assigned_user_id": "stu-102",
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
                "assigned_user": "Room 31",
                "assigned_user_email": None,
                "assigned_user_id": "room-sullivan-31",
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
                "assigned_user": "Room 31",
                "assigned_user_email": None,
                "assigned_user_id": "room-sullivan-31",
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
                "assigned_user": "Teacher SES31",
                "assigned_user_email": "teacher.ses31@example.local",
                "assigned_user_id": "staff-ses31",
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
            "assigned_user_email": None,
            "assigned_user_id": None,
        }

    def create_asset(
        self,
        device_type: str,
        asset_tag: str | None = None,
        serial_number: str | None = None,
        location_id: str | None = None,
        assigned_user: str | None = None,
        notes: str | None = None,
    ) -> dict:
        return {
            "success": True,
            "mock": True,
            "message": "Mock Incident IQ update completed",
            "device_type": device_type,
            "asset_tag": asset_tag,
            "serial_number": serial_number,
            "location_id": location_id,
            "assigned_user": assigned_user,
            "notes": notes,
        }

    def update_asset(
        self,
        asset_id: str | None = None,
        asset_tag: str | None = None,
        serial_number: str | None = None,
        location_id: str | None = None,
        status: str | None = None,
        assigned_user: str | None = None,
        notes: str | None = None,
    ) -> dict:
        return {
            "success": True,
            "mock": True,
            "message": "Mock Incident IQ update completed",
            "asset_id": asset_id,
            "asset_tag": asset_tag,
            "serial_number": serial_number,
            "location_id": location_id,
            "status": status,
            "assigned_user": assigned_user,
            "notes": notes,
        }
