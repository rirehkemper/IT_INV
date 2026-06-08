from functools import lru_cache

from app.config import get_settings, get_env_debug_info
from app.connectors.google_admin import MockGoogleAdminConnector
from app.connectors.incident_iq import MockIncidentIQConnector
from app.connectors.interfaces import GoogleAdminConnector, IncidentIQConnector
from app.connectors.real_google_admin import RealGoogleAdminConnector
from app.connectors.real_incident_iq import RealIncidentIQConnector


@lru_cache(maxsize=1)
def _get_settings():
    return get_settings()


def get_google_connector() -> GoogleAdminConnector:
    settings = _get_settings()
    if settings.enable_real_google_reads:
        return RealGoogleAdminConnector()
    return MockGoogleAdminConnector()


def get_incident_iq_connector() -> IncidentIQConnector:
    settings = _get_settings()
    if settings.enable_real_iiq_reads:
        return RealIncidentIQConnector()
    return MockIncidentIQConnector()


def get_api_status() -> dict:
    settings = _get_settings()
    google_connector = RealGoogleAdminConnector()
    iiq_connector = RealIncidentIQConnector()

    google_config_ok, _ = google_connector._validate_read_config()  # intentional internal check for status view
    iiq_config_ok, _ = iiq_connector._validate_read_config()  # intentional internal check for status view

    return {
        "google_real_reads_enabled": settings.enable_real_google_reads,
        "google_live_updates_enabled": settings.enable_live_google_updates,
        "google_config_present": google_config_ok,
        "iiq_real_reads_enabled": settings.enable_real_iiq_reads,
        "iiq_live_updates_enabled": settings.enable_live_iiq_updates,
        "iiq_config_present": iiq_config_ok,
        "live_updates_warning": settings.enable_live_google_updates or settings.enable_live_iiq_updates,
        "debug": get_env_debug_info(),
    }


def get_iiq_test_config() -> dict:
    """Build IIQ test page configuration."""
    settings = _get_settings()
    
    return {
        "iiq_real_reads_enabled": settings.enable_real_iiq_reads,
        "base_url_configured": bool(settings.iiq_base_url),
        "token_configured": bool(settings.iiq_api_token),
        "auth_header": settings.iiq_auth_header,
        "auth_scheme": settings.iiq_auth_scheme,
        "asset_search_path": settings.iiq_asset_search_path,
        "assets_by_location_path": settings.iiq_assets_by_location_path,
        "location_query_param": settings.iiq_location_query_param,
        "request_timeout_seconds": settings.iiq_request_timeout_seconds,
        "asset_search_method": settings.iiq_asset_search_method,
        "asset_tag_facet": settings.iiq_asset_tag_facet,
        "serial_facet": settings.iiq_serial_facet,
        "room_filter_mode": settings.iiq_room_filter_mode,
        "full_asset_page_size": settings.iiq_full_asset_page_size,
        "full_asset_cache_seconds": settings.iiq_full_asset_cache_seconds,
        "rooms_path": settings.iiq_rooms_path,
        "rooms_page_size": settings.iiq_rooms_page_size,
        "debug": get_env_debug_info(),
    }
