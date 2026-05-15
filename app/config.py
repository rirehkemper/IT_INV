from functools import lru_cache

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings

load_dotenv()


class Settings(BaseSettings):
    app_name: str = Field(default="School District Inventory")
    app_env: str = Field(default="development")
    debug: bool = Field(default=True)
    database_url: str = Field(default="sqlite:///./inventory.db")
    secret_key: str = Field(default="local-dev-secret")

    google_admin_base_url: str = Field(default="https://mock-google-admin.local")
    google_admin_customer_id: str = Field(default="mock-customer-id")
    google_admin_service_account_path: str = Field(default="path/to/mock-service-account.json")

    incident_iq_base_url: str = Field(default="https://mock-incidentiq.local")
    incident_iq_api_key: str = Field(default="mock-api-key")

    default_actor: str = Field(default="inventory-tech")

    class Config:
        env_file = ".env"
        case_sensitive = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
