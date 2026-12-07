# Configuration

All configuration is managed through the `Config` class in [spend_report_dc/spend_report_dc/config.py](../spend_report_dc/spend_report_dc/config.py). Values are loaded from a `.env` file at startup. Missing required variables cause the service to fail fast with a clear error.

---

## Environment File Setup

Create a `.env` file in the `spend_report_dc/` directory (same level as `manage.py`). This file is excluded from version control via `.gitignore`.

```
spend_report_dc/
└── .env    ← create this file
```

---

## Required Environment Variables

### Azure AD Authentication

| Variable | Description |
|----------|-------------|
| `AZURE_TENANT_ID` | Azure Active Directory tenant ID |
| `AZURE_CLIENT_ID` | Service principal / app registration client ID |
| `AZURE_CLIENT_SECRET` | Service principal client secret |

### Azure Key Vault

| Variable | Description |
|----------|-------------|
| `KEY_VAULT_URL` | Azure Key Vault endpoint URL |
| `AZURE_DATABASE_DWH_SECRET` | Key Vault secret name for DWH connection string |
| `AZURE_DATABASE_DMF_SECRET` | Key Vault secret name for DMF connection string |
| `INRS_DATABASE_SECRET` | Key Vault secret name for INRS connection string |

### Database (Dev/Direct Access)

| Variable | Description |
|----------|-------------|
| `DB_SERVER_DEV` | Development SQL Server hostname |
| `DB_NAME_DEV` | Development database name |
| `DB_SERVER_PROD` | Production SQL Server hostname |
| `DB_NAME_PROD` | Production database name |

### Application Config

| Variable | Description |
|----------|-------------|
| `FLOW_URL` | Power Automate / Azure Logic App webhook URL for MS Teams notifications |
| `DEFAULT_MANUFACTURER` | Fallback manufacturer name when no match is found |
| `WIRE_TYPES` | Comma-separated list of wire type identifiers for wire detection logic |

---

## Configuration Validation

On startup, `Config.validate()` checks that all required variables are present. If any are missing, the service raises an exception and will not start. This prevents silent failures due to misconfiguration.

---

## Accessing Config in Code

Import and instantiate the `Config` class:

```python
from spend_report_dc.config import Config

config = Config()
flow_url = config.FLOW_URL
default_mfr = config.DEFAULT_MANUFACTURER
```

---

## Environment Selection

Pass `"DEV"` or `"PROD"` as the `Environment` parameter in API requests. The cleanup engine uses this to select the appropriate Azure SQL connection credentials (`DB_SERVER_DEV`/`DB_NAME_DEV` vs `DB_SERVER_PROD`/`DB_NAME_PROD`).
