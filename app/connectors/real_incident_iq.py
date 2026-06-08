import json
import logging
import os
import time
from typing import Any, Dict, Optional

import requests

from app.config import get_settings

logger = logging.getLogger(__name__)


class RealIncidentIQConnector:
    """Real Incident IQ read-only connector.

    Confirmed IIQ behavior for this environment:
    - Asset search uses POST /api/v1.0/assets.
    - Request body uses Filters + Paging.
    - Asset tag search facet: AssetTag, with Value.
    - Serial search facet: AssetSerialNumber, with Value.
    - Asset responses are wrapped under response["Items"].
    - Room/location facets were tested and are not reliable server-side filters.
      Room inventory therefore uses paginated asset retrieval and local filtering.

    Live write methods intentionally remain disabled unless a future milestone
    explicitly enables them behind feature flags.
    """

    _all_assets_cache: list[dict[str, Any]] | None = None
    _all_assets_cache_time: float | None = None

    def __init__(self) -> None:
        self.settings = get_settings()
        self.base_url = (self.settings.iiq_base_url or "").rstrip("/")
        self.api_token = self._resolve_api_token()
        self.auth_header = self.settings.iiq_auth_header or "Authorization"
        self.auth_scheme = self.settings.iiq_auth_scheme or "Bearer"
        self.asset_search_path = self.settings.iiq_asset_search_path or "/api/v1.0/assets"
        self.assets_by_location_path = self.settings.iiq_assets_by_location_path or self.asset_search_path
        self.timeout_seconds = int(self.settings.iiq_request_timeout_seconds or 30)
        self.asset_search_method = (self.settings.iiq_asset_search_method or "POST").upper()
        self.asset_tag_facet = self.settings.iiq_asset_tag_facet or "AssetTag"
        self.serial_facet = self.settings.iiq_serial_facet or "AssetSerialNumber"
        self.room_filter_mode = (self.settings.iiq_room_filter_mode or "local").lower()
        self.full_asset_page_size = int(self.settings.iiq_full_asset_page_size or 500)
        self.full_asset_cache_seconds = int(self.settings.iiq_full_asset_cache_seconds or 300)
        self.max_asset_pages = int(self.settings.iiq_max_asset_pages or 25)
        self.rooms_path = self.settings.iiq_rooms_path or "/api/v1.0/locations/rooms"
        self.rooms_page_size = int(self.settings.iiq_rooms_page_size or 5000)

    def _resolve_api_token(self) -> str | None:
        """Resolve API token with legacy env aliases supported."""
        return (
            self.settings.iiq_api_token
            or os.getenv("IIQ_API_TOKEN")
            or os.getenv("INCIDENT_IQ_API_KEY")
            or os.getenv("Incident_IQ_API_Key")
        )

    def _validate_read_config(self) -> tuple[bool, str | None]:
        if not self.base_url:
            return False, "Missing IIQ_BASE_URL"
        if not self.api_token:
            return False, "Missing IIQ_API_TOKEN"
        return True, None

    def _build_headers(self) -> dict[str, str]:
        auth_value = f"{self.auth_scheme} {self.api_token}".strip()
        return {
            self.auth_header: auth_value,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[dict] = None,
        json_body: Optional[dict] = None,
    ) -> dict[str, Any]:
        """Perform a safe HTTP request and return a structured result."""
        is_valid, error = self._validate_read_config()
        if not is_valid:
            return {
                "success": False,
                "status_code": None,
                "data": None,
                "error": error,
                "message": f"IIQ configuration incomplete: {error}",
            }

        path = path if path.startswith("/") else f"/{path}"
        url = f"{self.base_url}{path}"
        method_upper = method.upper()

        try:
            response = requests.request(
                method_upper,
                url,
                headers=self._build_headers(),
                params=params,
                json=json_body,
                timeout=self.timeout_seconds,
            )

            response_preview = response.text[:500] if response.text else ""
            if response.status_code >= 400:
                try:
                    error_data = response.json()
                except Exception:
                    error_data = response_preview

                message = f"IIQ API returned {response.status_code}"
                if response.status_code == 405:
                    message = "Method not allowed. The endpoint exists, but this HTTP method is not accepted."

                return {
                    "success": False,
                    "status_code": response.status_code,
                    "data": None,
                    "error": str(error_data),
                    "message": message,
                    "allowed_methods": response.headers.get("Allow"),
                    "response_preview": response_preview,
                    "content_type": response.headers.get("Content-Type"),
                }

            try:
                data = response.json()
            except Exception as exc:
                return {
                    "success": False,
                    "status_code": response.status_code,
                    "data": None,
                    "error": f"Response not JSON: {str(exc)}",
                    "message": "IIQ API response was not valid JSON",
                    "response_preview": response_preview,
                    "content_type": response.headers.get("Content-Type"),
                }

            return {
                "success": True,
                "status_code": response.status_code,
                "data": data,
                "error": None,
                "message": "OK",
                "content_type": response.headers.get("Content-Type"),
            }

        except requests.Timeout:
            return {
                "success": False,
                "status_code": None,
                "data": None,
                "error": "Request timeout",
                "message": f"IIQ API request timed out after {self.timeout_seconds}s",
            }
        except requests.ConnectionError as exc:
            return {
                "success": False,
                "status_code": None,
                "data": None,
                "error": "Connection error",
                "message": f"Failed to connect to IIQ: {type(exc).__name__}",
            }
        except Exception as exc:
            return {
                "success": False,
                "status_code": None,
                "data": None,
                "error": str(exc),
                "message": f"Unexpected error: {type(exc).__name__}",
            }

    @staticmethod
    def _nested(raw: dict[str, Any], *path: str, default: Any = None) -> Any:
        current: Any = raw
        for part in path:
            if not isinstance(current, dict):
                return default
            current = current.get(part)
            if current is None:
                return default
        return current

    @staticmethod
    def _first_non_empty(*values: Any) -> Any:
        for value in values:
            if value is not None and value != "":
                return value
        return None

    @staticmethod
    def _stringify(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            return value
        return str(value)

    def _parse_google_custom_fields(self, raw_asset: dict[str, Any]) -> dict[str, Any]:
        """Extract Google sync details from IIQ CustomFieldValues when present."""
        result: dict[str, Any] = {}
        for custom_field in raw_asset.get("CustomFieldValues") or []:
            if not isinstance(custom_field, dict):
                continue
            value = custom_field.get("Value")
            if not value or not isinstance(value, str):
                continue
            try:
                parsed = json.loads(value)
            except Exception:
                continue
            if isinstance(parsed, list) and parsed:
                parsed_obj = parsed[0]
            elif isinstance(parsed, dict):
                parsed_obj = parsed
            else:
                continue
            if not isinstance(parsed_obj, dict):
                continue

            # These keys were observed in the IIQ Google sync custom field.
            mapping = {
                "LastLoginDate": "google_last_login_date",
                "LastSyncDate": "google_last_sync_date",
                "OrgUnitPath": "google_org_unit_path",
                "OrgUnitPathNormalized": "google_org_unit_path_normalized",
                "RecentUserEmail": "google_recent_user_email",
            }
            for source_key, target_key in mapping.items():
                if parsed_obj.get(source_key):
                    result[target_key] = parsed_obj.get(source_key)
        return result

    def _infer_device_type(self, raw_asset: dict[str, Any]) -> str | None:
        category = self._nested(raw_asset, "Model", "Category", "Name")
        model_name = self._first_non_empty(
            self._nested(raw_asset, "Model", "ModelName"),
            self._nested(raw_asset, "Model", "Name"),
            raw_asset.get("Name"),
        )
        asset_type_name = raw_asset.get("AssetTypeName")
        text = " ".join(str(x).lower() for x in [category, model_name, asset_type_name] if x)

        if "chromebook" in text or category == "Chromebooks":
            return "Chromebook"
        if "mitel" in text or "phone" in text:
            return "Phone"
        if "smart" in text and ("board" in text or "panel" in text):
            return "Smart Panel"
        if "projector" in text:
            return "Projector"
        if "cart" in text:
            return "Chromebook Cart"
        if "latitude" in text or "thinkcentre" in text or "desktop" in text:
            return "Windows PC"
        return category or asset_type_name or model_name

    def _normalize_asset(self, raw_asset: dict[str, Any]) -> dict[str, Any]:
        """Normalize a single IIQ asset object into app-friendly fields."""
        if not isinstance(raw_asset, dict):
            return {
                "found": False,
                "source_system": "Incident IQ",
                "error": "Invalid asset object",
            }

        status_name = self._first_non_empty(
            self._nested(raw_asset, "Status", "Name"),
            raw_asset.get("Status"),
        )
        if isinstance(status_name, dict):
            status_name = status_name.get("Name")

        location_name = self._first_non_empty(
            self._nested(raw_asset, "Location", "Name"),
            raw_asset.get("LocationName"),
            raw_asset.get("Location"),
        )
        if isinstance(location_name, dict):
            location_name = location_name.get("Name")

        room_name = self._first_non_empty(
            self._nested(raw_asset, "LocationRoom", "NameFormatted"),
            self._nested(raw_asset, "LocationRoom", "Name"),
            raw_asset.get("LocationRoomName"),
            raw_asset.get("LocationRoomNameSort"),
        )
        if isinstance(room_name, dict):
            room_name = room_name.get("NameFormatted") or room_name.get("Name")

        site_name = self._first_non_empty(
            self._nested(raw_asset, "Site", "Name"),
            raw_asset.get("SiteName"),
        )
        if isinstance(site_name, dict):
            site_name = site_name.get("Name")

        model_name = self._first_non_empty(
            self._nested(raw_asset, "Model", "ModelName"),
            self._nested(raw_asset, "Model", "Name"),
            raw_asset.get("ModelName"),
            raw_asset.get("Name"),
        )
        category = self._first_non_empty(
            self._nested(raw_asset, "Model", "Category", "Name"),
            raw_asset.get("CategoryName"),
        )

        first_name = raw_asset.get("OwnerFirstName")
        last_name = raw_asset.get("OwnerLastName")
        owner_email = raw_asset.get("OwnerEmail")
        owner_id = self._first_non_empty(raw_asset.get("OwnerId"), raw_asset.get("OwnerUserId"))
        assigned_user = " ".join([x for x in [first_name, last_name] if x]).strip() or None

        # Some tenants may return owner/user as nested objects instead.
        raw_user = self._first_non_empty(
            raw_asset.get("AssignedUser"),
            raw_asset.get("assignedUser"),
            raw_asset.get("Owner"),
            raw_asset.get("owner"),
            raw_asset.get("User"),
            raw_asset.get("AssignedTo"),
            raw_asset.get("CheckedOutTo"),
        )
        if isinstance(raw_user, dict):
            assigned_user = assigned_user or self._first_non_empty(
                raw_user.get("Name"),
                raw_user.get("DisplayName"),
                raw_user.get("FullName"),
                raw_user.get("name"),
                raw_user.get("displayName"),
                raw_user.get("fullName"),
            )
            owner_email = owner_email or self._first_non_empty(
                raw_user.get("Email"),
                raw_user.get("EmailAddress"),
                raw_user.get("email"),
                raw_user.get("emailAddress"),
            )
            owner_id = owner_id or self._first_non_empty(raw_user.get("Id"), raw_user.get("UserId"), raw_user.get("id"), raw_user.get("userId"))
        elif isinstance(raw_user, str):
            assigned_user = assigned_user or raw_user

        google_fields = self._parse_google_custom_fields(raw_asset)
        if not assigned_user and google_fields.get("google_recent_user_email"):
            # In Google sync data this is a recent user, not necessarily formal assignment.
            assigned_user = google_fields.get("google_recent_user_email")

        asset_id = raw_asset.get("AssetId") or raw_asset.get("Id") or raw_asset.get("id")
        asset_tag = raw_asset.get("AssetTag") or raw_asset.get("assetTag")
        serial_number = raw_asset.get("SerialNumber") or raw_asset.get("serialNumber")

        location_display = " > ".join([x for x in [location_name, room_name] if x]) or location_name or room_name

        normalized = {
            "found": True,
            "source_system": "Incident IQ",
            "asset_id": asset_id,
            "asset_tag": self._stringify(asset_tag),
            "serial_number": self._stringify(serial_number),
            "name": raw_asset.get("Name"),
            "device_type": self._infer_device_type(raw_asset),
            "asset_type": raw_asset.get("AssetTypeName"),
            "inventory_type": raw_asset.get("AssetInventoryTypeName"),
            "model": model_name,
            "category": category,
            "location": location_display,
            "location_name": location_name,
            "location_id": raw_asset.get("LocationId"),
            "room": room_name,
            "room_id": raw_asset.get("LocationRoomId"),
            "site": site_name,
            "site_id": raw_asset.get("SiteId"),
            "status": status_name,
            "assigned_user": assigned_user,
            "assigned_user_email": owner_email,
            "assigned_user_id": owner_id,
            "assignment_source": "Incident IQ" if assigned_user else None,
            "google_last_login_date": google_fields.get("google_last_login_date"),
            "google_last_sync_date": google_fields.get("google_last_sync_date"),
            "google_org_unit_path": google_fields.get("google_org_unit_path"),
            "google_org_unit_path_normalized": google_fields.get("google_org_unit_path_normalized"),
            "google_recent_user_email": google_fields.get("google_recent_user_email"),
            "raw_summary": {
                "keys_present": list(raw_asset.keys()),
                "asset_id": asset_id,
                "asset_tag": self._stringify(asset_tag),
                "serial_number": self._stringify(serial_number),
                "location_id": raw_asset.get("LocationId"),
                "room_id": raw_asset.get("LocationRoomId"),
                "location_name": location_name,
                "room_name": room_name,
            },
        }
        return normalized

    def _extract_items(self, response_data: Any) -> list[dict[str, Any]]:
        if isinstance(response_data, list):
            return [x for x in response_data if isinstance(x, dict)]
        if not isinstance(response_data, dict):
            return []
        for key in ("Items", "items", "Assets", "assets", "Data", "data", "Results", "results"):
            value = response_data.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
        return []

    def _paging_total_rows(self, response_data: Any) -> int | None:
        if not isinstance(response_data, dict):
            return None
        paging = response_data.get("Paging") or response_data.get("paging") or {}
        if isinstance(paging, dict):
            total = paging.get("TotalRows") or paging.get("totalRows")
            if isinstance(total, int):
                return total
        item_count = response_data.get("ItemCount") or response_data.get("itemCount")
        return item_count if isinstance(item_count, int) else None

    def _asset_search_post(self, filters: list[dict[str, Any]], page_size: int = 5) -> dict[str, Any]:
        body = {
            "Filters": filters,
            "Paging": {
                "PageIndex": 0,
                "PageSize": page_size,
            },
        }
        return self._request("POST", self.asset_search_path, json_body=body)

    def _search_first_by_filter(self, facet: str, value: str, page_size: int = 5) -> dict[str, Any]:
        result = self._asset_search_post([{"Facet": facet, "Value": value}], page_size=page_size)
        if not result.get("success"):
            return {
                "found": False,
                "source_system": "Incident IQ",
                "error": result.get("message"),
                "status_code": result.get("status_code"),
                "raw_result": {k: v for k, v in result.items() if k != "data"},
            }
        items = self._extract_items(result.get("data"))
        if not items:
            return {"found": False, "source_system": "Incident IQ"}
        normalized = self._normalize_asset(items[0])
        normalized["search_total_rows"] = self._paging_total_rows(result.get("data"))
        normalized["search_facet"] = facet
        return normalized

    def search_asset(self, asset_tag: str | None = None, serial_number: str | None = None) -> dict:
        """Search for a single asset by IIQ asset tag or serial number."""
        asset_tag = asset_tag.strip() if isinstance(asset_tag, str) else asset_tag
        serial_number = serial_number.strip() if isinstance(serial_number, str) else serial_number
        if not asset_tag and not serial_number:
            return {"found": False, "source_system": "Incident IQ", "error": "No search criteria provided"}

        # Prefer serial when present because it is usually more globally stable.
        search_attempts: list[tuple[str, str, str]] = []
        if serial_number:
            search_attempts.append(("serial", self.serial_facet, serial_number))
        if asset_tag:
            search_attempts.append(("asset_tag", self.asset_tag_facet, asset_tag))

        # Forgiving cross-field fallback: technicians sometimes scan/paste a serial
        # into the asset-tag field or vice versa.
        if asset_tag:
            search_attempts.append(("asset_tag_as_serial", self.serial_facet, asset_tag))
        if serial_number:
            search_attempts.append(("serial_as_asset_tag", self.asset_tag_facet, serial_number))

        seen: set[tuple[str, str]] = set()
        last_error: dict[str, Any] | None = None
        for attempt_name, facet, value in search_attempts:
            key = (facet, value)
            if key in seen:
                continue
            seen.add(key)
            result = self._search_first_by_filter(facet, value)
            if result.get("found"):
                result["matched_by"] = attempt_name
                return result
            if result.get("error"):
                last_error = result

        response: dict[str, Any] = {
            "found": False,
            "source_system": "Incident IQ",
            "asset_tag": asset_tag,
            "serial_number": serial_number,
        }
        if last_error:
            response["error"] = last_error.get("error")
            response["status_code"] = last_error.get("status_code")
        return response

    def _fetch_all_assets(self, force_refresh: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Fetch all IIQ assets using POST /assets paging and cache briefly."""
        now = time.time()
        if (
            not force_refresh
            and self._all_assets_cache is not None
            and self._all_assets_cache_time is not None
            and now - self._all_assets_cache_time < self.full_asset_cache_seconds
        ):
            return self._all_assets_cache, {
                "success": True,
                "from_cache": True,
                "pages_fetched": 0,
                "total_assets": len(self._all_assets_cache),
            }

        all_raw: list[dict[str, Any]] = []
        total_rows: int | None = None
        page_index = 0
        pages_fetched = 0
        last_status_code: int | None = None

        while page_index < self.max_asset_pages:
            body = {
                "Filters": [],
                "Paging": {
                    "PageIndex": page_index,
                    "PageSize": self.full_asset_page_size,
                },
            }
            result = self._request("POST", self.asset_search_path, json_body=body)
            last_status_code = result.get("status_code")
            if not result.get("success"):
                return all_raw, {
                    "success": False,
                    "from_cache": False,
                    "pages_fetched": pages_fetched,
                    "total_assets": len(all_raw),
                    "status_code": last_status_code,
                    "message": result.get("message"),
                    "error": result.get("error"),
                }

            data = result.get("data")
            items = self._extract_items(data)
            total_rows = total_rows if total_rows is not None else self._paging_total_rows(data)
            all_raw.extend(items)
            pages_fetched += 1

            if not items:
                break
            if total_rows is not None and len(all_raw) >= total_rows:
                break
            if len(items) < self.full_asset_page_size:
                break
            page_index += 1

        self.__class__._all_assets_cache = all_raw
        self.__class__._all_assets_cache_time = now
        return all_raw, {
            "success": True,
            "from_cache": False,
            "pages_fetched": pages_fetched,
            "total_assets": len(all_raw),
            "reported_total_rows": total_rows,
            "status_code": last_status_code,
        }

    @staticmethod
    def _normalize_compare(value: Any) -> str:
        return str(value or "").strip().lower()

    def _asset_matches_location(
        self,
        normalized: dict[str, Any],
        location_id: str | None = None,
        room_id: str | None = None,
        location_name: str | None = None,
        room_name: str | None = None,
    ) -> bool:
        location_id_n = self._normalize_compare(location_id)
        room_id_n = self._normalize_compare(room_id)
        location_name_n = self._normalize_compare(location_name)
        room_name_n = self._normalize_compare(room_name)

        if location_id_n and self._normalize_compare(normalized.get("location_id")) == location_id_n:
            return True
        if room_id_n and self._normalize_compare(normalized.get("room_id")) == room_id_n:
            return True
        if location_name_n and self._normalize_compare(normalized.get("location_name")) == location_name_n:
            return True
        if room_name_n and self._normalize_compare(normalized.get("room")) == room_name_n:
            return True
        return False

    def list_assets_by_location(
        self,
        location_id: str | None = None,
        room_id: str | None = None,
        location_name: str | None = None,
        room_name: str | None = None,
    ) -> list[dict]:
        """List assets by location using local filtering.

        IIQ's server-side room/location facets were tested and returned all assets.
        Therefore this method fetches all assets with pagination and filters locally.

        For backwards compatibility, the first argument ``location_id`` is matched
        against both normalized location_id and room_id. This lets existing
        LocationMapping.incident_iq_location_id values store either IIQ building
        LocationId or IIQ room LocationRoomId.
        """
        if not any([location_id, room_id, location_name, room_name]):
            return []

        raw_assets, meta = self._fetch_all_assets()
        if not meta.get("success"):
            logger.warning("IIQ full asset fetch failed during local location filter: %s", meta)
            return []

        matches: list[dict[str, Any]] = []
        for raw in raw_assets:
            normalized = self._normalize_asset(raw)
            if self._asset_matches_location(
                normalized,
                location_id=location_id,
                room_id=room_id or location_id,  # compatibility: match first arg as either field
                location_name=location_name,
                room_name=room_name,
            ):
                matches.append(normalized)

        return matches

    def test_connection(self) -> dict[str, Any]:
        """Run a harmless read-only connectivity test against IIQ assets."""
        body = {
            "Filters": [],
            "Paging": {
                "PageIndex": 0,
                "PageSize": 1,
            },
        }
        result = self._request("POST", self.asset_search_path, json_body=body)
        if not result.get("success"):
            return result
        data = result.get("data") or {}
        return {
            "success": True,
            "status_code": result.get("status_code"),
            "message": "IIQ read-only test succeeded",
            "item_count": data.get("ItemCount") if isinstance(data, dict) else None,
            "total_rows": self._paging_total_rows(data),
            "content_type": result.get("content_type"),
        }


    def _extract_room_items(self, response_data: Any) -> list[dict[str, Any]]:
        """Extract room/location rows from a flexible IIQ response wrapper."""
        if isinstance(response_data, list):
            return [x for x in response_data if isinstance(x, dict)]
        if not isinstance(response_data, dict):
            return []
        for key in ("Items", "items", "Rooms", "rooms", "Data", "data", "Results", "results"):
            value = response_data.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
        return []

    def _normalize_room(self, raw_room: dict[str, Any]) -> dict[str, Any]:
        """Normalize a single IIQ room object.

        IIQ room endpoint response shapes can vary by tenant/version. This method
        keeps the raw record and extracts the fields our mapping workflow needs.
        """
        if not isinstance(raw_room, dict):
            return {"found": False, "raw": raw_room}

        room_id = self._first_non_empty(
            raw_room.get("LocationRoomId"),
            raw_room.get("RoomId"),
            raw_room.get("Id"),
            raw_room.get("id"),
            self._nested(raw_room, "LocationRoom", "LocationRoomId"),
        )
        room_name = self._first_non_empty(
            raw_room.get("NameFormatted"),
            raw_room.get("LocationRoomName"),
            raw_room.get("LocationRoomNameSort"),
            raw_room.get("RoomName"),
            raw_room.get("Name"),
            self._nested(raw_room, "LocationRoom", "NameFormatted"),
            self._nested(raw_room, "LocationRoom", "Name"),
        )
        location_id = self._first_non_empty(
            raw_room.get("LocationId"),
            raw_room.get("BuildingId"),
            self._nested(raw_room, "Location", "LocationId"),
            self._nested(raw_room, "Building", "LocationId"),
        )
        location_name = self._first_non_empty(
            raw_room.get("LocationName"),
            raw_room.get("BuildingName"),
            raw_room.get("SchoolName"),
            self._nested(raw_room, "Location", "Name"),
            self._nested(raw_room, "Building", "Name"),
        )
        site_id = self._first_non_empty(raw_room.get("SiteId"), self._nested(raw_room, "Site", "SiteId"))
        site_name = self._first_non_empty(raw_room.get("SiteName"), self._nested(raw_room, "Site", "Name"))
        is_deleted = bool(raw_room.get("IsDeleted", False))
        is_available = raw_room.get("IsAvailable")

        label = " > ".join([str(x) for x in [location_name, room_name] if x]) or str(room_name or location_name or "")
        return {
            "found": True,
            "room_id": self._stringify(room_id),
            "room_name": self._stringify(room_name),
            "location_id": self._stringify(location_id),
            "location_name": self._stringify(location_name),
            "site_id": self._stringify(site_id),
            "site_name": self._stringify(site_name),
            "is_deleted": is_deleted,
            "is_available": is_available,
            "label": label,
            "raw": raw_room,
        }

    def list_rooms(self, include_deleted: bool = False) -> dict[str, Any]:
        """List IIQ rooms using the read-only rooms endpoint.

        Confirmed support guidance: GET /api/v1.0/locations/rooms?p=0&$s=5000.
        """
        params = {"p": 0, "$s": self.rooms_page_size}
        result = self._request("GET", self.rooms_path, params=params)
        if not result.get("success"):
            return {
                "success": False,
                "rooms": [],
                "status_code": result.get("status_code"),
                "message": result.get("message"),
                "error": result.get("error"),
            }

        raw_rooms = self._extract_room_items(result.get("data"))
        normalized = [self._normalize_room(row) for row in raw_rooms]
        if not include_deleted:
            normalized = [row for row in normalized if not row.get("is_deleted")]
        normalized = [row for row in normalized if row.get("room_id") or row.get("room_name")]
        return {
            "success": True,
            "rooms": normalized,
            "raw_count": len(raw_rooms),
            "normalized_count": len(normalized),
            "status_code": result.get("status_code"),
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
        if not self.settings.enable_live_iiq_updates:
            return {
                "success": False,
                "mock": False,
                "message": "Live Incident IQ updates are disabled by configuration.",
            }
        return {
            "success": False,
            "mock": False,
            "message": "Live Incident IQ create is not implemented in this milestone.",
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
        if not self.settings.enable_live_iiq_updates:
            return {
                "success": False,
                "mock": False,
                "message": "Live Incident IQ updates are disabled by configuration.",
            }
        return {
            "success": False,
            "mock": False,
            "message": "Live Incident IQ update is not implemented in this milestone.",
        }
