# Library Functions

Shared utility functions used across both `srdc_app` and `hist_srdc_app`. Each app has its own copy:

- [spend_report_dc/srdc_app/library_functions.py](../spend_report_dc/srdc_app/library_functions.py)
- [spend_report_dc/hist_srdc_app/library_functions.py](../spend_report_dc/hist_srdc_app/library_functions.py)

---

## Database Functions

### `get_db_records_as_df(conn, query, params=None)`

Executes a `SELECT` query and returns results as a `pandas.DataFrame`.

| Parameter | Type | Description |
|-----------|------|-------------|
| `conn` | pyodbc connection | Active database connection |
| `query` | str | SQL SELECT statement |
| `params` | tuple/list | Optional query parameters (parameterized queries) |

Returns an empty DataFrame if no rows are found.

---

### `set_db_records(conn, query, params=None)`

Executes an `INSERT`, `UPDATE`, or `DELETE` statement with deadlock retry logic.

| Parameter | Type | Description |
|-----------|------|-------------|
| `conn` | pyodbc connection | Active database connection |
| `query` | str | SQL DML statement |
| `params` | tuple/list | Optional query parameters |

**Deadlock handling:** Retries up to 3 times on SQL deadlock errors (error 1205). Raises the exception after all retries are exhausted.

---

## Logging

### `write_tracing_logs(data, filename_prefix)`

Writes a CSV log file to the `logs/` directory for debugging and audit trails. Filename includes a timestamp to prevent overwrites.

| Parameter | Type | Description |
|-----------|------|-------------|
| `data` | list/DataFrame | Data to write |
| `filename_prefix` | str | Prefix for the log filename |

---

## Notifications

### `notify_ms_teams(flow_url, message)`

Posts a notification message to an MS Teams channel via a Power Automate Logic App webhook.

| Parameter | Type | Description |
|-----------|------|-------------|
| `flow_url` | str | Power Automate webhook URL (`FLOW_URL` from config) |
| `message` | str/dict | Message payload |

---

## Utility Functions

### `check_is_date(value)`

Returns `True` if the given string matches a date pattern (`MM/DD/YYYY` or similar). Uses regex matching.

---

### `trim_leading_zeros(input_string)`

Strips leading zeros from a string. Returns the trimmed string, or the original if it becomes empty.

```python
trim_leading_zeros("00123")  # → "123"
trim_leading_zeros("000")    # → "0"  (preserves at least one character)
```

---

### `sanitize_filename(name)`

Converts an arbitrary string into a safe filename by replacing or removing characters that are invalid in file system paths.

---

### `create_dictionary(obj)`

Serializes an object to a JSON-formatted string. Used for logging complex objects.

---

### `df_to_dict(df)`

Converts a `pandas.DataFrame` to a formatted dictionary string. Used for debug logging of query results.

---

## Database Connection

Connections are established using `pyodbc` with the ODBC Driver 17 for SQL Server:

```
DRIVER={ODBC Driver 17 for SQL Server};
SERVER=<server>;
DATABASE=<database>;
TrustServerCertificate=yes;
Authentication=ActiveDirectoryMSI (or token-based)
```

Azure AD token-based authentication is used in production. The token is retrieved via MSAL at startup.
