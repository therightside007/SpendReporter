# API Reference

## Endpoints

### POST `/ExecuteMFRCleanupEngineAI/`

Manufacturer AI cleanup engine. Normalizes manufacturer names on invoice/PO header records.

**Handler:** `srdc_app.views.execute_mfr_cleanup_engine_ai`

#### Request Body (JSON)

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `Environment` | string | Yes | `"DEV"` or `"PROD"` |
| `IsQueueDispatcher` | string/bool | No | Set `"true"` to run in queue dispatcher mode |
| `SourceValue` | string | No | Set `"HEADER"` to process a single invoice header |
| `InvoiceNumber` | string | Conditional | Required when `SourceValue=HEADER` |
| `PurchaseOrder` | string | No | PO number for single-header processing |
| `InvoiceSource` | string | No | Source system identifier |
| `RunId` | string | No | Unique run identifier for tracking |

#### Processing Modes

**Queue Dispatcher Mode**

Populates the processing queue with pending invoice headers. Returns immediately after queue population.

```json
POST /ExecuteMFRCleanupEngineAI/
{
  "IsQueueDispatcher": "true",
  "Environment": "PROD",
  "RunId": "RUN_20240101_001"
}
```

Response:
```
HTTP 200 OK
"Queue populated successfully"
```

**Header Mode (Single Record)**

Processes one invoice header synchronously.

```json
POST /ExecuteMFRCleanupEngineAI/
{
  "SourceValue": "HEADER",
  "Environment": "PROD",
  "InvoiceNumber": "INV-123456",
  "PurchaseOrder": "PO-789"
}
```

Response:
```
HTTP 200 OK
"Header processed"
```

**Batch Mode (Default)**

Spawns a background thread to process all queued items. Returns immediately with HTTP 202.

```json
POST /ExecuteMFRCleanupEngineAI/
{
  "Environment": "PROD",
  "RunId": "RUN_20240101_001"
}
```

Response:
```
HTTP 202 Accepted
"Processing started"
```

---

### POST `/HistRunCleanupEngineAI/`

Historical run cleanup engine. Same interface and processing modes as the primary endpoint, but operates on historical run data.

**Handler:** `hist_srdc_app.views.hist_run_cleanup_engine_ai`

Request body and response format are identical to `/ExecuteMFRCleanupEngineAI/`.

---

## Error Responses

| Status | Meaning |
|--------|---------|
| 200 OK | Synchronous request completed successfully |
| 202 Accepted | Batch processing started in background |
| 400 Bad Request | Missing required parameters or invalid JSON |
| 500 Internal Server Error | Unhandled exception during processing |

Error responses include a plain-text body with the exception message and traceback.

---

## Notes

- All endpoints use `POST` — `GET` requests are not supported
- Requests must be JSON (`Content-Type: application/json`)
- CSRF verification is disabled; requests must come from trusted internal sources
- Batch mode (HTTP 202) is fire-and-forget — callers should poll queue status for completion
