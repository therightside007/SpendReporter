# Spend Report Data Cleaning (SRDC)

## Project Overview
Django REST API service that performs AI-assisted spend report data cleaning — normalizing manufacturer names and processing invoice/PO header records. Runs as a background service triggered via HTTP POST endpoints.

## Architecture

### Django Project: `spend_report_dc/`
Two Django apps:
- **`srdc_app/`** — current/active cleanup engine (manufacturer AI cleanup)
- **`hist_srdc_app/`** — historical run cleanup engine

### Key Endpoints (`spend_report_dc/urls.py`)
- `POST /ExecuteMFRCleanupEngineAI/` — manufacturer cleanup engine (srdc_app)
- `POST /HistRunCleanupEngineAI/` — historical run cleanup engine (hist_srdc_app)

### Request Flow
Both endpoints share the same two-mode pattern:
1. **Queue Dispatcher mode** (`IsQueueDispatcher=true`): calls `populate_queues()` synchronously, returns immediately
2. **Header mode** (`SourceValue=HEADER`): processes a single invoice header synchronously via `clean_up_engine()`
3. **Batch mode** (default): spawns a background thread calling `process_queue_items()`, returns HTTP 202 immediately

## Configuration
- All secrets and config loaded from `.env` via `spend_report_dc/spend_report_dc/config.py` (`Config` class)
- `.env` is NOT committed — required variables are validated at startup via `Config.validate()`
- Key config variables: `AZURE_DATABASE_DWH_SECRET`, `AZURE_DATABASE_DMF_SECRET`, `INRS_DATABASE_SECRET`, `AZURE_TENANT_ID`, `AZURE_CLIENT_ID/SECRET`, Azure DB dev/prod credentials, `FLOW_URL`, `DEFAULT_MANUFACTURER`, `WIRE_TYPES`

## Key Files
- [spend_report_dc/srdc_app/ai_manufacturer_cleanup_engine.py](spend_report_dc/srdc_app/ai_manufacturer_cleanup_engine.py) — core AI cleanup logic
- [spend_report_dc/srdc_app/library_functions.py](spend_report_dc/srdc_app/library_functions.py) — shared utility functions
- [spend_report_dc/hist_srdc_app/historical_run_cleanup_engine.py](spend_report_dc/hist_srdc_app/historical_run_cleanup_engine.py) — historical cleanup logic
- [spend_report_dc/hist_srdc_app/library_functions.py](spend_report_dc/hist_srdc_app/library_functions.py) — hist app utilities
- [spend_report_dc/srdc_app/get_tax_rate_and_code.py](spend_report_dc/srdc_app/get_tax_rate_and_code.py) — tax rate/code lookup
- [spend_report_dc/spend_report_dc/config.py](spend_report_dc/spend_report_dc/config.py) — centralized config (all env vars)

## Tech Stack
- Python / Django 5.x + Django REST Framework
- Azure (identity, key vault, database connections via `pyodbc`)
- `msal` for Azure AD authentication
- `pandas` / `openpyxl` / `numpy` for data processing
- MS Teams notifications via Azure Logic App (`FLOW_URL`)

## Pre-commit Hooks
Configured in `.pre-commit-config.yaml`:
- **bandit** — security linting (config: `bandit.yaml`)
- **ruff** — Python linting/style
- **codespell** — spell checking

Run before committing: `pre-commit run --all-files`

## Running the Server
```bash
cd spend_report_dc
python manage.py runserver
```
A `.bat` file exists for the production VM: `spend_report_dc/spend_report_dc/SRDC_PROD_Server_AI - VM09.bat`

## Database
- Development uses SQLite (`db.sqlite3`) for Django's ORM
- Production data lives in Azure SQL (DWH/DMF) accessed via `pyodbc` with Azure AD token auth — NOT Django ORM

## Notes
- Views use `@csrf_exempt` since requests come from internal Azure services
- Queue status values: `NEW`, `INPROGRESS`, `COMPLETED`, `RETRIED`, `NORECORDS`, `FAILED`
- `RETRIED` status triggers creation of a new queue entry for retry
- Notifications go to MS Teams via Power Automate flow URL
