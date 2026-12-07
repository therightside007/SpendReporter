# Architecture Overview

## System Purpose

The Spend Report Data Cleaning (SRDC) service is a Django REST API that performs AI-assisted normalization of manufacturer names and processing of invoice/PO header records from spend report data. It runs as a persistent background service triggered via HTTP POST requests from internal Azure services.

---

## High-Level Architecture

```
Internal Azure Services
         │
         │  HTTP POST
         ▼
┌─────────────────────────┐
│   Django REST API        │
│   (spend_report_dc/)     │
│                          │
│  ┌──────────────────┐    │
│  │   srdc_app/      │    │  ──▶  Azure SQL (DWH/DMF)
│  │  MFR Cleanup     │    │  ──▶  Azure SQL (INRS)
│  │  Engine (AI)     │    │  ──▶  Azure Key Vault
│  └──────────────────┘    │  ──▶  External AI API
│                          │  ──▶  MS Teams (Power Automate)
│  ┌──────────────────┐    │
│  │  hist_srdc_app/  │    │
│  │  Historical Run  │    │
│  │  Cleanup Engine  │    │
│  └──────────────────┘    │
└─────────────────────────┘
```

---

## Django Project Structure

```
spend_report_dc/
├── spend_report_dc/          # Django project package
│   ├── settings.py           # Django settings
│   ├── urls.py               # URL routing (2 endpoints)
│   ├── config.py             # Centralized env var config
│   ├── asgi.py
│   └── wsgi.py
│
├── srdc_app/                 # Active manufacturer cleanup app
│   ├── views.py
│   ├── ai_manufacturer_cleanup_engine.py
│   ├── library_functions.py
│   └── get_tax_rate_and_code.py
│
├── hist_srdc_app/            # Historical run cleanup app
│   ├── views.py
│   ├── historical_run_cleanup_engine.py
│   └── library_functions.py
│
└── Input/                    # Excel mapping data files
```

---

## API Endpoints

| Method | URL | App | Description |
|--------|-----|-----|-------------|
| POST | `/ExecuteMFRCleanupEngineAI/` | `srdc_app` | Manufacturer cleanup engine |
| POST | `/HistRunCleanupEngineAI/` | `hist_srdc_app` | Historical run cleanup engine |

---

## Request Processing Modes

Both endpoints share the same three-mode pattern, controlled by request body parameters:

### Mode 1 — Queue Dispatcher
**Trigger:** `IsQueueDispatcher=true` in request body

Calls `populate_queues()` synchronously to build the processing queue, then returns immediately. This is the first step in a run — it discovers all pending invoice headers and enqueues them for processing.

```
POST /ExecuteMFRCleanupEngineAI/
{ "IsQueueDispatcher": "true", "Environment": "PROD", ... }
  │
  └─▶ populate_queues()  ──▶  INSERT queue entries  ──▶  200 OK
```

### Mode 2 — Header Mode (Single Record)
**Trigger:** `SourceValue=HEADER` in request body

Processes a single invoice header synchronously. Used for on-demand, record-level reprocessing.

```
POST /ExecuteMFRCleanupEngineAI/
{ "SourceValue": "HEADER", "InvoiceNumber": "...", ... }
  │
  └─▶ clean_up_engine()  ──▶  process one header  ──▶  200 OK
```

### Mode 3 — Batch Mode (Default)
**Trigger:** All other requests

Spawns a background thread to call `process_queue_items()`, then immediately returns HTTP 202 Accepted. The background thread processes all queued items.

```
POST /ExecuteMFRCleanupEngineAI/
{ "Environment": "PROD", ... }
  │
  ├─▶ HTTP 202 Accepted  (immediate response)
  │
  └─▶ [background thread]
        └─▶ process_queue_items()  ──▶  process all queue items
```

---

## Data Flow — Manufacturer Cleanup

```
Invoice Header Record
        │
        ▼
┌───────────────────┐
│  Step 1: APN Match│  ──▶  Query AIML by Archkey Part Number
└───────────────────┘
        │ no match
        ▼
┌───────────────────┐
│  Step 2: UPC Match│  ──▶  Query AIML by UPC
└───────────────────┘
        │ no match
        ▼
┌───────────────────────────┐
│  Step 3-5: MFG Name Match │  ──▶  Query clean manufacturer mapping table
└───────────────────────────┘
        │ no match
        ▼
┌──────────────────────────────┐
│  Step 4-5: Description Match │  ──▶  Match against description mapping
└──────────────────────────────┘
        │ no match
        ▼
┌───────────────────────┐
│  Wire/LOT Detection   │  ──▶  "GENERIC WIRE" or "LOT"
└───────────────────────┘
        │ no match
        ▼
┌───────────────────┐
│  AI API Fallback  │  ──▶  External AI endpoint (Bearer token auth)
└───────────────────┘
        │
        ▼
  Update DB Records
  (tracking + detail tables)
```

---

## Queue Status Lifecycle

```
          populate_queues()
                │
                ▼
             [ NEW ]
                │
    process_queue_items() picks up
                │
                ▼
          [ INPROGRESS ]
                │
       ┌────────┴────────┐
       ▼                 ▼
  [ COMPLETED ]     [ FAILED ]
                          │
                     [ RETRIED ] ──▶  creates new NEW entry
                          │
                    [ NORECORDS ]  (nothing to process)
```

---

## Database Architecture

| Database | Purpose | Access Method |
|----------|---------|---------------|
| Azure SQL — DWH | Primary data warehouse | pyodbc + Azure AD token |
| Azure SQL — DMF | Manufacturer/mapping data | pyodbc + Azure AD token |
| Azure SQL — INRS | Purchase order data | pyodbc + Azure AD token |
| SQLite (`db.sqlite3`) | Django internals (dev only) | Django ORM |

All production data access uses raw SQL via `pyodbc`. No Django ORM models are used for business data. Azure AD authentication tokens are retrieved at startup and refreshed via MSAL.

---

## External Integrations

| Service | Purpose |
|---------|---------|
| Azure Key Vault | Stores DB connection strings and secrets |
| Azure AD (MSAL) | Authentication tokens for DB and AI API access |
| External AI API | Manufacturer name normalization (Bearer token) |
| MS Teams (Power Automate) | Notifications via `FLOW_URL` Logic App webhook |
| zip-tax.com API | Tax rate lookup by address (tax endpoint) |

---

## Security

- All secrets are loaded from `.env` via the `Config` class — never hard-coded
- Azure Key Vault is the authoritative secret store for DB credentials
- CSRF is disabled (`@csrf_exempt`) since all requests come from internal Azure services
- Pre-commit hooks enforce security linting via Bandit
