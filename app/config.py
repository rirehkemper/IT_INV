import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings

# Resolve project root (parent of app/ folder where config.py lives)
BASE_DIR = Path(__file__).resolve().parents[1]
ENV_PATH = BASE_DIR / ".env"

# Explicitly load .env from the project root
load_dotenv(dotenv_path=ENV_PATH, override=True)


def get_env_debug_info() -> dict:
    """Return debug information about .env file loading."""
    env_exists = ENV_PATH.exists()
    
    token_source = None
    if os.getenv("IIQ_API_TOKEN"):
        token_source = "IIQ_API_TOKEN"
    elif os.getenv("INCIDENT_IQ_API_KEY"):
        token_source = "INCIDENT_IQ_API_KEY"
    elif os.getenv("Incident_IQ_API_Key"):
        token_source = "Incident_IQ_API_Key"

    return {
        "env_file_path": str(ENV_PATH),
        "env_file_exists": env_exists,
        "enable_real_iiq_reads": os.getenv("ENABLE_REAL_IIQ_READS", "false").lower() == "true",
        "iiq_base_url_configured": bool(os.getenv("IIQ_BASE_URL")),
        "iiq_api_token_configured": bool(token_source),
        "iiq_api_token_source": token_source,
        "iiq_asset_search_method": os.getenv("IIQ_ASSET_SEARCH_METHOD", "POST"),
        "iiq_asset_tag_facet": os.getenv("IIQ_ASSET_TAG_FACET", "AssetTag"),
        "iiq_serial_facet": os.getenv("IIQ_SERIAL_FACET", "AssetSerialNumber"),
        "iiq_room_filter_mode": os.getenv("IIQ_ROOM_FILTER_MODE", "local"),
        "iiq_rooms_path": os.getenv("IIQ_ROOMS_PATH", "/api/v1.0/locations/rooms"),
        "iiq_rooms_page_size": os.getenv("IIQ_ROOMS_PAGE_SIZE", "5000"),
    }


class Settings(BaseSettings):
    app_name: str = Field(default="School District Inventory")
    app_env: str = Field(default="development")
    debug: bool = Field(default=True)
    database_url: str = Field(default="sqlite:///./inventory.db")
    secret_key: str = Field(default="local-dev-secret")

    google_admin_base_url: str = Field(default="https://mock-google-admin.local")
    google_admin_customer_id: str = Field(default="mock-customer-id")
    google_admin_service_account_path: str = Field(default="path/to/mock-service-account.json")
    google_customer_id: str | None = Field(default=None)
    google_delegated_admin_email: str | None = Field(default=None)
    google_service_account_file: str | None = Field(default=None)
    google_readonly_scope: str = Field(default="https://www.googleapis.com/auth/admin.directory.device.chromeos.readonly")

    incident_iq_base_url: str = Field(default="https://mock-incidentiq.local")
    incident_iq_api_key: str = Field(default="mock-api-key")
    iiq_base_url: str | None = Field(default=None)
    iiq_api_token: str | None = Field(default=None)
    iiq_auth_header: str = Field(default="Authorization")
    iiq_auth_scheme: str = Field(default="Bearer")
    iiq_asset_search_path: str = Field(default="/api/v1.0/assets")
    iiq_assets_by_location_path: str = Field(default="/api/v1.0/assets")
    iiq_location_query_param: str = Field(default="locationId")
    iiq_request_timeout_seconds: int = Field(default=30)
    iiq_asset_search_method: str = Field(default="POST")
    iiq_asset_tag_facet: str = Field(default="AssetTag")
    iiq_serial_facet: str = Field(default="AssetSerialNumber")
    iiq_room_filter_mode: str = Field(default="local")
    iiq_full_asset_page_size: int = Field(default=500)
    iiq_full_asset_cache_seconds: int = Field(default=300)
    iiq_max_asset_pages: int = Field(default=25)
    iiq_rooms_path: str = Field(default="/api/v1.0/locations/rooms")
    iiq_rooms_page_size: int = Field(default=5000)

    enable_real_google_reads: bool = Field(default=False)
    enable_real_iiq_reads: bool = Field(default=False)
    enable_live_google_updates: bool = Field(default=False)
    enable_live_iiq_updates: bool = Field(default=False)

    default_actor: str = Field(default="inventory-tech")

    class Config:
        env_file = str(ENV_PATH)
        case_sensitive = False
        extra = "allow"


@lru_cache
def get_settings() -> Settings:
    return Settings()
