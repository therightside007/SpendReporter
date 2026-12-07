import os
from pathlib import Path

from dotenv import load_dotenv

# Correctly import the Path class from pathlib
project_root_dir = Path(__file__).resolve().parent.parent

# Load the .env file from the project root directory
dotenv_path = project_root_dir / ".env"
load_dotenv(dotenv_path)

class Config:
    """Centralized configuration class for project-wide variables."""

    AZURE_DATABASE_DWH_SECRET = os.getenv("AZURE_DATABASE_DWH_SECRET")
    SECRET_KEY = os.getenv("SECRET_KEY")
    TIME_OUT_TIME = int(os.getenv("TIME_OUT_TIME"))
    AZURE_TENANT_ID = os.getenv("AZURE_TENANT_ID")
    AZURE_CLIENT_ID = os.getenv("AZURE_CLIENT_ID")
    AZURE_CLIENT_SECRET = os.getenv("AZURE_CLIENT_SECRET")
    AZURE_CLIENT_SECRET_AI = os.getenv("AZURE_CLIENT_SECRET_AI")
    AZURE_DATABASE_DMF_SECRET = os.getenv("AZURE_DATABASE_DMF_SECRET")
    INRS_DATABASE_SECRET = os.getenv("INRS_DATABASE_SECRET")
    ALLOWED_HOSTS = os.getenv("ALLOWED_HOSTS", "").split(",")

    AZURE_DATABASE_DEV_CLIENT_ID = os.getenv("AZURE_DATABASE_DEV_CLIENT_ID")
    AZURE_DATABASE_DEV_CLIENT_SECRET = os.getenv("AZURE_DATABASE_DEV_CLIENT_SECRET")
    AZURE_DATABASE_DEV_SCOPE = os.getenv("AZURE_DATABASE_DEV_SCOPE")
    AZURE_DATABASE_DEV_TENANT_ID = os.getenv("AZURE_DATABASE_DEV_TENANT_ID")
    AZURE_DATABASE_DEV_API_URL = os.getenv("AZURE_DATABASE_DEV_API_URL")

  # DB Configuration
    SDPDWH_SECRET_NAME = os.getenv("SDPDWH_SECRET_NAME")
    DBRX_SDP_SECRET_NAME = os.getenv("DBRX_SDP_SECRET_NAME")
    DBRX_SDP_HTTP_PATH = os.getenv("DBRX_SDP_HTTP_PATH")
    DBRX_SDP_WAREHOUSE_ID = os.getenv("DBRX_SDP_WAREHOUSE_ID")
    DBRX_SDP_CATALOG_NAME = os.getenv("DBRX_SDP_CATALOG_NAME")

    # PROD-specific Azure database variables
    AZURE_DATABASE_PROD_CLIENT_ID = os.getenv("AZURE_DATABASE_PROD_CLIENT_ID")
    AZURE_DATABASE_PROD_CLIENT_SECRET = os.getenv("AZURE_DATABASE_PROD_CLIENT_SECRET")
    AZURE_DATABASE_PROD_SCOPE = os.getenv("AZURE_DATABASE_PROD_SCOPE")
    AZURE_DATABASE_PROD_TENANT_ID = os.getenv("AZURE_DATABASE_PROD_TENANT_ID")
    AZURE_DATABASE_PROD_API_URL = os.getenv("AZURE_DATABASE_PROD_API_URL")
    FLOW_URL = os.getenv("FLOW_URL")
    DEFAULT_MANUFACTURER = os.getenv("DEFAULT_MANUFACTURER", "UNDEFINED")
    WIRE_TYPES = os.getenv("WIRE_TYPES", "THHN,XHHW").split(",")

    AZURE_COSMOS_ENDPOINT = os.getenv("AZURE_COSMOS_ENDPOINT")
    AZURE_COSMOS_KEY = os.getenv("AZURE_COSMOS_KEY")
    AZURE_COSMOS_PROD_ENDPOINT = os.getenv("AZURE_COSMOS_PROD_ENDPOINT")
    AZURE_COSMOS_PROD_KEY = os.getenv("AZURE_COSMOS_PROD_KEY")
    AZURE_COSMOS_DATABASE_DEV = os.getenv(
        "AZURE_COSMOS_DATABASE_DEV", "spend_report_dev"
    )
    AZURE_COSMOS_DATABASE_PROD = os.getenv(
        "AZURE_COSMOS_DATABASE_PROD", "spend_report_prod"
    )
    AZURE_COSMOS_AI_JOBS_CONTAINER = os.getenv(
        "AZURE_COSMOS_AI_JOBS_CONTAINER", "ai_jobs"
    )

    @classmethod
    def validate(cls):
        """Check if all required environment variables are set."""

        # List of all the required environment variables
        required = [
            "AZURE_DATABASE_DWH_SECRET",
            "SECRET_KEY",
            "TIME_OUT_TIME",
            "AZURE_TENANT_ID",
            "AZURE_CLIENT_ID",
            "AZURE_CLIENT_SECRET",
            "ALLOWED_HOSTS",
            "AZURE_DATABASE_DMF_SECRET",
            "INRS_DATABASE_SECRET",
            "DBRX_SDP_SECRET_NAME",
            "DBRX_SDP_HTTP_PATH",
            "DBRX_SDP_WAREHOUSE_ID",
            "DBRX_SDP_CATALOG_NAME",
            "AZURE_DATABASE_DEV_CLIENT_ID",
            "AZURE_DATABASE_DEV_CLIENT_SECRET",
            "AZURE_DATABASE_DEV_SCOPE",
            "AZURE_DATABASE_DEV_TENANT_ID",
            "AZURE_DATABASE_DEV_API_URL",
            "AZURE_DATABASE_PROD_CLIENT_ID",
            "AZURE_DATABASE_PROD_CLIENT_SECRET",
            "AZURE_DATABASE_PROD_SCOPE",
            "AZURE_DATABASE_PROD_TENANT_ID",
            "AZURE_DATABASE_PROD_API_URL",
            "AZURE_CLIENT_SECRET_AI",
            "DEFAULT_MANUFACTURER",
            "WIRE_TYPES",
            "FLOW_URL",
            "AZURE_COSMOS_ENDPOINT",
            "AZURE_COSMOS_KEY",
        ]

        for var in required:
            if not getattr(cls, var):
                raise ValueError(f"❌ Missing required environment variable: {var}")

        print("✅ All required environment variables are set.")

# Run validation to check if all environment variables are loaded
Config.validate()
