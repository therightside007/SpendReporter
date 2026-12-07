# Cleanup Engine

The cleanup engine is the core business logic for normalizing manufacturer names on invoice/PO records. It lives in:

- **Active:** [spend_report_dc/srdc_app/ai_manufacturer_cleanup_engine.py](../spend_report_dc/srdc_app/ai_manufacturer_cleanup_engine.py)
- **Historical:** [spend_report_dc/hist_srdc_app/historical_run_cleanup_engine.py](../spend_report_dc/hist_srdc_app/historical_run_cleanup_engine.py)

Both files share the same structure and function signatures. This document describes the active (`srdc_app`) engine; the historical engine behaves identically.

---

## Global State

The engine uses module-level globals set during `initialize_variable()`. These persist for the lifetime of a processing run:

| Global | Description |
|--------|-------------|
| `DBEnvironment` | `"DEV"` or `"PROD"` — controls which credentials are used |
| `Schema` | DB schema prefix (currently empty string) |
| `Azure_server/database/username/password` | DWH connection credentials |
| `Azure_server_DMF/...` | DMF connection credentials |
| `INRS_server/database/username/password` | INRS (PO) connection credentials |
| `gbl_DiscList_df` | Description-to-manufacturer mapping (lazy-loaded from Excel) |
| `ExcludedCleanMFR` | List of generic/special manufacturer names excluded from certain matching steps |
| `gbl_defined_generic_items` | Subset of generic names that are kept as-is (e.g., `"GENERIC WIRE"`) |

---

## Initialization

### `initialize_variable(environment)`

Called once at the start of each processing run (batch or single header). Performs:

1. Creates a dated log directory: `C:\SPND_RPT_PRCS_AI\{ENV}\{YYYY-MM-DD}\`
2. Connects to Azure Key Vault `AKS-KV-RPA-PA-{ENV}` using `ClientSecretCredential`
3. Retrieves three Key Vault secrets and parses each into server/username/database/password components (pipe-delimited in the secret's `content_type` field)
4. Sets all DB credential globals
5. Initializes `gbl_DiscList_df` as empty (it is lazy-loaded later)
6. Sets `ExcludedCleanMFR` and `gbl_defined_generic_items` lists

**Key Vault secret format:** Each secret stores `server|username|database` in `content_type` and the password in `value`.

---

## Entry Points

| Function | Called From | Purpose |
|----------|-------------|---------|
| `populate_queues(env, src_val, server_details, top_count, queue_status)` | View — Queue Dispatcher mode | Discovers pending headers, inserts queue records |
| `clean_up_engine(hdr_id, po_num, env, is_rental, source_value, invoice_details_df, input_details, ai_detail_id_list, bulk_ai_call)` | View — Header mode; also called internally by batch mode | Processes a single invoice header end-to-end |
| `process_queue_items(env, top_count, max_retry_count, source_value, queue_status, server_detail)` | View — Batch mode (background thread) | Processes all matching queue items in bulk |

---

## Manufacturer Resolution — Full Step Sequence

The main orchestration function is `get_clean_manufacturer()`. It tries each step in order and stops at the first match.

```
Invoice Line Item
       │
       ├─── Pre-check: item description is FEE / TAX / FREIGHT / ADJUSTMENTS?
       │         └─▶ Set clean_manufacturer directly, skip engine  (Step: NM)
       │
       ├─── Pre-check: identify_discount_item()  →  DISCOUNTS?
       │         └─▶ Set clean_manufacturer = "DISCOUNTS", skip engine (Step: NM)
       │
       ├─── Pre-check: identify_processed_status() → already processed on another header?
       │         └─▶ Copy result from parent record (Step: COPY_FROM_PARENT)
       │
       ├─── Step 1: APN Match   (get_aiml_trainable_table_data, source_match="APN")
       │         └─▶ Query AIML.IVCE_XCTN_LLM_TRNL_MFR_REF / PRDT_REF by AKS_PRT_NUM
       │
       ├─── Step 2: UPC Match   (get_aiml_trainable_table_data, source_match="UPC")
       │         └─▶ Validate UPC, query same AIML tables by UPC_CD
       │
       ├─── Steps 4–5: Manufacturer Name / Description Match
       │         └─▶ get_clean_mfg_data() — loads RPAO.MFR_DTL + Excel DesciptionMatch sheet
       │         └─▶ get_clean_manufacturer_from_mgf():
       │               Step 4: match raw MFR_NM / CLN_MFR_NM in mapping table (IS_MFR=Y)
       │               Step 5: match ITM_LDSC against MFR_NM in description mapping (IS_MFR=N)
       │
       ├─── Wire type detection
       │         └─▶ Check ITM_LDSC against Config.WIRE_TYPES  →  "GENERIC WIRE"
       │
       ├─── LOT detection
       │         └─▶ Check ITM_LDSC matches pattern ^LOT[:;_^]  →  "LOT"
       │
       ├─── Step 6: PO Manufacturer Match
       │         └─▶ get_manufacturer_from_po() — query INRS PoDetail/PoMaster by PO number
       │         └─▶ get_clean_mfg_data([po_manufacturer], ...) + get_clean_manufacturer_from_mgf()
       │
       ├─── Step 7: Description List Match
       │         └─▶ get_description_list_as_dict() — loads Excel DescriptionList sheet (lazy)
       │         └─▶ get_clean_mfr_from_disc_list() — longest-match substring search
       │
       └─── Fallback: Config.DEFAULT_MANUFACTURER
```

After resolution, `update_trkg_and_dtl()` writes the result back to the database. If `is_ai_call_needed=True` after that, the detail ID is added to the AI call list.

---

## Step Detail

### Step 1 & 2 — AIML  Match (`get_aiml_trainable_table_data`)

Queries `AIML.IVCE_XCTN_LLM_TRNL_MFR_REF` joined to `AIML.IVCE_XCTN_LLM_TRNL_PRDT_REF`.

- Step 1 tries `AKS_PRT_NUM` (Archkey Part Number) first
- Step 2 tries `UPC_CD` — the UPC is validated and normalized via `validate_upc()` before matching
- Returns the full matched row as a `pd.Series` (contains `MFR_NM`, `MPN`, `APN`, `UPC`, `UNSPSC_CD`, `SRC_NM`)

**MDM/AIML batch query:** Before the per-line loop, `get_aiml_trainable_table_data()` runs a single batch query for all APNs and UPCs in the header, building `mdm_item_master_df` once to avoid per-line round trips.

---

### Steps 4–5 — Manufacturer Mapping Table (`get_clean_manufacturer_from_mgf`)

Data source: `RPAO.MFR_DTL` (DWH) merged with `Input/Uncleaned_Description_Mapping.xlsx` sheet `DesciptionMatch`.

The mapping DataFrame has three columns: `MFR_NM`, `CLN_MFR_NM`, `IS_MFR`.

| `IS_MFR` | Meaning |
|----------|---------|
| `Y` | Row came from `MFR_DTL` — a manufacturer name mapping |
| `N` | Row came from Excel — a description-to-manufacturer mapping |

**Step 4** — Tries `CLN_MFR_NM == in_mfr` first, then `MFR_NM == in_mfr` (both with `IS_MFR=Y`, spaces stripped, uppercased).

**Step 5** — If Step 4 fails, tries `MFR_NM == in_desc` with `IS_MFR=N` (description match).

**Batch loading:** `get_clean_mfg_data()` is called once per header (guarded by `is_mfg_query_executed`). It queries all manufacturer names and descriptions for the entire header at once.

---

### Step 6 — PO Manufacturer Match (`get_manufacturer_from_po`)

Queries INRS database: `SELECT DISTINCT(Manufacturer) FROM PoDetail JOIN PoMaster WHERE PoNumber = ?`

Only used when:
- No match found in Steps 1–5
- A PO number is available
- The result from Steps 1–5 is `None`, empty, or in `ExcludedCleanMFR`

If exactly one distinct manufacturer is found in the PO, it is then run through `get_clean_mfg_data()` + `get_clean_manufacturer_from_mgf()` to get the normalized name.

Both the PO query and the PO manufacturer mapping are each cached per header (`is_po_query_executed`, `is_po_mfg_query_executed`).

---

### Step 7 — Description List Match (`get_clean_mfr_from_disc_list`)

Data source: `Input/Uncleaned_Description_Mapping.xlsx` sheet `DescriptionList`, loaded by `get_description_list_as_dict()`.

Rows are sorted by keyword length descending (longest first) so more specific matches take priority. Iterates all rows and returns the first row where the keyword is a substring of the item description (case-insensitive).

This is a last-resort lookup before falling back to `DEFAULT_MANUFACTURER`.

---

### AI API Fallback (`call_ai_api`)

Called for line items where `is_ai_call_needed=True` after all lookup steps.

**Request payload:**
```json
{
  "id": "<uuid>",
  "invoice_detail_ids": ["<dtl_id1>", "<dtl_id2>", ...],
  "local_test": false,
  "classify": true
}
```

**Authentication:** OAuth2 client credentials flow — posts to `https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token`, then uses the resulting `access_token` as a Bearer header on the API call.

**Retry:** Token fetch retries up to 3 times. API call itself does not retry on failure.

**Bulk vs per-header mode:**
- In batch mode (`bulk_ai_call=True`): detail IDs accumulate across all headers, then a single API call is made per UUID group at the end of the run
- In header mode (`bulk_ai_call=False`): API is called immediately after processing each header

**After API response:**

| API Status | Detail lines | Duplicate lines |
|------------|-------------|-----------------|
| `SUCCESS` | Set `IVCE_LNE_STAT = 'AI'` | Set `IVCE_LNE_STAT = 'AI-PENDING-DUPL'` |
| `FAILED` | Set `IVCE_LNE_STAT = 'AI_API_ERROR'` | Set `IVCE_LNE_STAT = 'AI_API_ERROR_DUPL'` |

Failures also trigger an MS Teams notification via `notify_ms_teams()`.

---

## Special Line Types (Pre-Engine Bypass)

These are detected in `clean_up_engine()` before calling `get_clean_manufacturer()`:

| Condition | Assigned Manufacturer | `is_ai_call_needed` |
|-----------|----------------------|---------------------|
| `ITM_LDSC == "FEE"` | `"FEE"` | `False` |
| `ITM_LDSC == "TAX"` | `"TAX"` | `False` |
| `ITM_LDSC == "FREIGHT"` or `"FREIGHT - LINE ITEM"` | `"FREIGHT"` | `False` |
| `ITM_LDSC == "ADJUSTMENTS"` | `"AP ADJUSTMENT"` | `False` |
| `identify_discount_item()` returns non-empty | `"DISCOUNTS"` | `False` |

Step name for all of these: `"NM"` (Named Match).

---

## Duplicate Line Handling (`identify_processed_status`)

Before processing each line, if `IVCE_LNE_STAT IS NULL`, the engine checks whether an identical line (same `MFR_NM + MFR_PRT_NUM + ITM_LDSC` combination) on the same `IVCE_NUM` has already been processed on a *different* header.

**Match key:** Concatenation of `MFR_NM + MFR_PRT_NUM + ITM_LDSC`, uppercased, spaces/CR/LF removed.

If a previously processed record is found:
- `update_trkg_and_dtl()` copies the parent's cleaned fields directly (no AI call)
- Confidence scores and step names from `RPAO.IVCE_TRKG_MSTR` are propagated via an UPSERT

---

## Database Write-Back (`update_trkg_and_dtl`)

Called for every processed line item. Handles three cases based on what `clean_manufacturer` is:

### Case 1 — Previously processed duplicate (`processed_status` is a DataFrame)

Copies the parent record's cleaned fields directly into `RPAO.IVCE_DTL`:
- `CLN_MFR_AI_NM`, `CLN_MFR_PRT_NUM`, `CLN_AKS_PRT_NUM`, `CLN_UPC_NUM`, `CLN_UNSPSC_CD`, `CLN_DESC_LDSC`, `IVCE_LNE_STAT`, `IVCE_VRFN_IND`, `RNTL_IND`, `CTGY_ID`

Then UPSERTs `RPAO.IVCE_TRKG_MSTR` — copies all confidence scores and step names from the parent's tracking record.

### Case 2 — Matched by lookup (string result)

Updates `RPAO.IVCE_DTL`:
- `CLN_MFR_AI_NM = clean_manufacturer`
- `IVCE_LNE_STAT`:
  - `"RC-RPA"` if `is_ai_call_needed=False` (resolved without AI)
  - `"AI-PENDING"` if the AI call is still needed
- `IVCE_VRFN_IND = "N"` for generic/special types; empty otherwise
- `CTGY_ID` — looked up from `AIML.IVCE_XCTN_CLSFR_CTGY_DTL` using a category type (`"FREIGHT"`, `"LABOR"`, `"GENERIC - OTHER"`, `"MATERIAL"`, etc.)

Then inserts/updates `RPAO.IVCE_TRKG_MSTR` with confidence percentages and identification step names (`RPA-APN`, `RPA-UPC`, `RPA-LOT`, `RPA-NM`, `RPA-UNDEFINED`).

### Case 3 — Matched from AIML (pd.Series result)

Updates `RPAO.IVCE_DTL` with all enriched fields from the AIML record:
- `CLN_MFR_AI_NM`, `CLN_MFR_PRT_NUM`, `CLN_AKS_PRT_NUM`, `CLN_UPC_NUM`, `CLN_UNSPSC_CD`
- `IVCE_LNE_STAT = "RC-RPA"` always (AIML match is always certain)
- `IVCE_VRFN_IND = "Y"` unless the source is `RPAO_IVCE_DTL`

**`IVCE_LNE_STAT IS NULL` filter:** All UPDATE statements include `AND IVCE_LNE_STAT IS NULL` to avoid overwriting records that were already processed (deduplication guard). The match is done by the composite `match_key` on `IVCE_NUM`.

After the update, a SELECT retrieves all `IVCE_DTL_UID` values that match the same `match_key` on the same `IVCE_NUM` — these are the duplicate rows. If they need an AI call, they are tracked in `duplicate_dtl_ids` and later set to `AI-PENDING-DUPL` or `AI_API_ERROR_DUPL`.

---

## Queue Management

### `populate_queues(env, src_val, server_details, top_count, queue_status)`

Queries `RPAO.IVCE_HDR` joined to `RPAO.IVCE_DTL` for headers where:
- `IVCE_INRS_PST_STAT = 'Y'` (posted to INRS)
- `CLN_MFR_AI_NM` is NULL (not yet cleaned)
- `IVCE_LNE_STAT IS NULL` (not yet processed)
- No existing entry in `RPAO.SPND_RPT_MSTR` created by `PY-SRDC`
- `REC_CRTD_DTTM >= 2025-01-01`

Results are deduplicated by `IVCE_HDR_UID` and inserted into `RPAO.SPND_RPT_MSTR` via `create_new_queue()`.

---

### `process_queue_items(env, top_count, max_retry_count, source_value, queue_status, server_detail)`

Batch processing entry point. Full flow:

1. Calls `initialize_variable(env)`
2. Queries `RPAO.SPND_RPT_MSTR` for up to `top_count` records where:
   - `REC_STAT_VAL LIKE queue_status` OR stuck in `AI-PENDING` / `INPROGRESS` for > 4 hours
   - `REC_STAT_VAL != 'COMPLETED'`
   - `SRC_NM = source_value` or `source_value-RETRIED`
   - `SPND_RPT_MSTR_NT LIKE server_detail%` (server filtering)
3. Batch-fetches all invoice detail rows for all found header IDs at once (single query with `IVCE_HDR_ID IN (...)`)
4. For each queue item: sets status to `INPROGRESS`, calls `clean_up_engine()` with `bulk_ai_call=True`
5. After all headers: makes a single `call_ai_api()` per UUID group with all accumulated detail IDs
6. Updates final queue statuses based on API response

**Stuck record recovery:** Records stuck in `AI-PENDING` or `INPROGRESS` for more than 4 hours are picked up and reprocessed automatically.

---

### `update_queue_status(status_value, comment, queue_id, retry_count, error_message, max_retry_count)`

Updates `RPAO.SPND_RPT_MSTR`. Retry logic:
- If status is `FAILED` or `ERROR` and `retry_count < max_retry_count` → sets status to `RETRIED`
- `RETRIED` status triggers the view to call `create_new_queue()` with a new `NEW` entry and `SRC_NM = original_source + "-RETRIED"`
- `INPROGRESS` updates only set `REC_STAT_VAL`; all other statuses also update `SPND_RPT_MSTR_NT`, `RTRY_CNT`, and `ERR_MSG_SDSC`

---

### `create_new_queue(header_id, po_number, source_value, is_rental, retry_count, server_detail, queue_status)`

Inserts a new row into `RPAO.SPND_RPT_MSTR` with:
- `IVCE_HDR_ID`, `PRCH_ORDR_NUM`, `SRC_NM`, `IS_RNTL_FLG`
- `REC_STAT_VAL = queue_status` (usually `"NEW"`)
- `RTRY_CNT = retry_count + 1`
- `REC_CRTD_BY_ID = REC_UPDD_BY_ID = 'PY-SRDC'`

---

## DB Tables Referenced

| Table | Schema | Purpose |
|-------|--------|---------|
| `IVCE_HDR` | `RPAO` | Invoice headers |
| `IVCE_DTL` | `RPAO` | Invoice line items (read + written) |
| `IVCE_TRKG_MSTR` | `RPAO` | Confidence scores and step tracking per line |
| `SPND_RPT_MSTR` | `RPAO` | Processing queue |
| `MFR_DTL` | `RPAO` | Manufacturer name mapping table |
| `IVCE_XCTN_LLM_TRNL_MFR_REF` | `AIML` | AIML manufacturer reference |
| `IVCE_XCTN_LLM_TRNL_PRDT_REF` | `AIML` | AIML product reference (APN/UPC) |
| `IVCE_XCTN_CLSFR_CTGY_DTL` | `AIML` | Category classification lookup |
| `PoDetail` / `PoMaster` | INRS | Purchase order data |

---

## UPC Processing

| Function | Input | Output / Behavior |
|----------|-------|-------------------|
| `calculate_upc_check_digit(upc11)` | 11-digit string | Returns check digit (int 0–9) using standard UPC-A algorithm (odd positions × 3 + even positions) |
| `validate_upc(upc)` | Any string | Returns normalized 12-digit UPC string if valid; `None` if invalid or wrong length. Pads 11-digit to 12 by appending check digit |
| `normalize_upc_1(upc_code)` | Any string | Zero-pads to 12 if shorter; truncates to 12 if longer |
| `normalize_upc_2(upc_code)` | Any string | Pads to 11 then prepends `"0"` to make 12; truncates first 11 digits if longer |
| `trim_leading_zeros(input_string)` | String | Strips leading zeros via `lstrip('0')` |

---

## Discount Line Detection

### `is_discount_line_strict(description)`

Returns `True` only when the description contains *exclusively* the words `promotion`, `promotions`, `discount`, `discounts`, `rebate`, `rebates` plus connectors (`and`, `&`, commas). Any other word returns `False`.

### `identify_discount_item(description)`

Wrapper that normalizes the string (`"and"` → `" "`, `"&"` → `" "`), then calls `is_discount_line_strict`. Returns `"DISCOUNTS"` on match, empty string otherwise.

---

## Key Column Names

| Column | Table | Description |
|--------|-------|-------------|
| `IVCE_HDR_ID` | `IVCE_DTL` | Foreign key to invoice header |
| `IVCE_DTL_UID` | `IVCE_DTL` | Primary key for detail line |
| `IVCE_NUM` | `IVCE_DTL` | Invoice number |
| `IVCE_LNE_STAT` | `IVCE_DTL` | Processing status of the line |
| `CLN_MFR_AI_NM` | `IVCE_DTL` | Cleaned manufacturer name (output) |
| `IVCE_VRFN_IND` | `IVCE_DTL` | Verification indicator (`Y`/`N`) |
| `AKS_PRT_NUM` | `IVCE_DTL` | Archkey part number |
| `UPC_CD` | `IVCE_DTL` | UPC code |
| `MFR_NM` | `IVCE_DTL` | Raw manufacturer name (input) |
| `ITM_LDSC` | `IVCE_DTL` | Item long description |
| `SPND_RPT_UID` | `SPND_RPT_MSTR` | Queue record primary key |
| `REC_STAT_VAL` | `SPND_RPT_MSTR` | Queue status |
| `RTRY_CNT` | `SPND_RPT_MSTR` | Retry counter |
| `ERR_MSG_SDSC` | `SPND_RPT_MSTR` | Last error message (truncated to 999 chars) |

---

## Logging

Each run generates timestamped CSV log files under `C:\SPND_RPT_PRCS_AI\{ENV}\{YYYY-MM-DD}\`:

| Log file prefix | Contents |
|----------------|---------|
| `DetailLog_YYYY-MM-DD-HH` | Per-line matching steps (APN, UPC, MFR, DESC, CLN_MFR) |
| `PerfomanceTest_DTL_LOG_...` | Per-line execution times |
| `PerfomanceTest_HDR_LOG_...` | Per-header execution times and record counts |
| `PreProcessedLog_...` | Duplicate/pre-processed record lookups |
