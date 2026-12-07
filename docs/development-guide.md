# Development Guide

## Prerequisites

- Python 3.10.11
- pip
- git
- ODBC Driver 17 for SQL Server
- Access to the Azure environment (Key Vault, Azure SQL, Azure AD app registration)

---

## Setup

```bash
# Clone the repository
git clone <repo-url>
cd "Spend Report Data Cleaning"

# Create and activate a virtual environment
python -m venv venv
source venv/Scripts/activate   # Windows (Git Bash)
# or
venv\Scripts\activate.bat      # Windows (cmd)

# Install dependencies
pip install -r requirements.txt

# Install pre-commit hooks
pre-commit install
```

---

## Environment Configuration

Create `spend_report_dc/.env` with the required variables. See [configuration.md](configuration.md) for the full list.

Minimum viable `.env` for local development:

```env
AZURE_TENANT_ID=<your-tenant-id>
AZURE_CLIENT_ID=<your-client-id>
AZURE_CLIENT_SECRET=<your-client-secret>
KEY_VAULT_URL=https://<your-keyvault>.vault.azure.net/
AZURE_DATABASE_DWH_SECRET=<dwh-secret-name>
AZURE_DATABASE_DMF_SECRET=<dmf-secret-name>
INRS_DATABASE_SECRET=<inrs-secret-name>
DB_SERVER_DEV=<dev-sql-server>
DB_NAME_DEV=<dev-db-name>
DB_SERVER_PROD=<prod-sql-server>
DB_NAME_PROD=<prod-db-name>
FLOW_URL=<power-automate-url>
DEFAULT_MANUFACTURER=UNKNOWN
WIRE_TYPES=WIRE,CABLE,CONDUIT
```

---

## Running the Server

```bash
cd spend_report_dc
python manage.py runserver
```

The server starts at `http://127.0.0.1:8000/`.

For the production VM, use the provided batch file:

```
spend_report_dc/spend_report_dc/SRDC_PROD_Server_AI - VM09.bat
```

---

## Code Quality

Three tools are enforced via pre-commit hooks. Run them manually before committing:

```bash
# Run all checks
pre-commit run --all-files

# Individual tools
bandit -r spend_report_dc/ -c bandit.yaml    # Security linting
ruff check spend_report_dc/                  # Style/linting
codespell spend_report_dc/                   # Spell checking
```

### Ruff Configuration

- Line length: 100 characters
- Rules enforced: E (pycodestyle errors), F (pyflakes), W (warnings), N (naming), I (isort)
- See [pyproject.toml](../pyproject.toml) for full config

### Bandit Configuration

- Security linting for common Python vulnerabilities
- Config: [bandit.yaml](../bandit.yaml)

---

## Project Layout

```
Spend Report Data Cleaning/
├── docs/                          # Project documentation (this folder)
├── spend_report_dc/               # Django project root
│   ├── manage.py
│   ├── .env                       # Local only — not committed
│   ├── db.sqlite3                 # SQLite dev database
│   ├── Input/                     # Excel mapping data files
│   ├── spend_report_dc/           # Django settings package
│   │   ├── config.py
│   │   ├── settings.py
│   │   └── urls.py
│   ├── srdc_app/                  # Active cleanup app
│   └── hist_srdc_app/             # Historical cleanup app
├── requirements.txt
├── pyproject.toml
├── bandit.yaml
├── .pre-commit-config.yaml
├── .codespellrc
├── CLAUDE.md
└── README.md
```

---

## Making API Requests Locally

```bash
# Queue Dispatcher — populate the queue
curl -X POST http://127.0.0.1:8000/ExecuteMFRCleanupEngineAI/ \
  -H "Content-Type: application/json" \
  -d '{"IsQueueDispatcher": "true", "Environment": "DEV"}'

# Batch mode — process all queued items (async)
curl -X POST http://127.0.0.1:8000/ExecuteMFRCleanupEngineAI/ \
  -H "Content-Type: application/json" \
  -d '{"Environment": "DEV"}'

# Single header — process one invoice
curl -X POST http://127.0.0.1:8000/ExecuteMFRCleanupEngineAI/ \
  -H "Content-Type: application/json" \
  -d '{"SourceValue": "HEADER", "Environment": "DEV", "InvoiceNumber": "INV-001"}'
```

---

## Adding a New Processing Step

To add a new manufacturer lookup step before the AI fallback:

1. Write a lookup function in `ai_manufacturer_cleanup_engine.py` following the pattern of `get_aiml_trainable_table_data()` — return `None` if no match found
2. Add the call inside `get_clean_manufacturer()` in the appropriate position in the step chain
3. Update this documentation

---

## Logs

Tracing logs are written to `spend_report_dc/logs/` as CSV files with timestamped filenames. Check these for per-record processing details when debugging a run.
