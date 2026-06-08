from typing import Protocol


class GoogleAdminConnector(Protocol):
    def list_chromeos_devices_by_ou(self, org_unit_path_api: str, include_children: bool = False) -> list[dict]:
        ...

    def search_chromeos_device(self, asset_tag: str | None = None, serial_number: str | None = None) -> dict:
        ...

    def update_chromeos_device_metadata(
        self,
        device_id: str | None = None,
        serial_number: str | None = None,
        annotated_asset_id: str | None = None,
        annotated_location: str | None = None,
        annotated_user: str | None = None,
        notes: str | None = None,
    ) -> dict:
        ...

    def move_chromeos_device_to_ou(
        self,
        device_id: str | None = None,
        serial_number: str | None = None,
        org_unit_path: str | None = None,
    ) -> dict:
        ...


class IncidentIQConnector(Protocol):
    def list_assets_by_location(self, location_id: str) -> list[dict]:
        ...

    def search_asset(self, asset_tag: str | None = None, serial_number: str | None = None) -> dict:
        ...

    def create_asset(
        self,
        device_type: str,
        asset_tag: str | None = None,
        serial_number: str | None = None,
        location_id: str | None = None,
        assigned_user: str | None = None,
        notes: str | None = None,
    ) -> dict:
        ...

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
        ...
