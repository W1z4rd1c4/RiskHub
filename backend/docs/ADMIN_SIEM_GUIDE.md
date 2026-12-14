# SIEM Integration Guide

This document describes how to integrate RiskHub structured JSON logs with external SIEM systems like Splunk, Elastic (ELK), or Azure Sentinel.

## Log Forwarding Architecture

RiskHub follows the **Log Forwarding** pattern (Option A). The application writes structured JSON logs to specific files, which are then picked up by a lightweight agent (e.g., Filebeat, Splunk Universal Forwarder) and forwarded to the central SIEM.

```mermaid
graph LR
    App[RiskHub App] -->|JSON| LogFiles[logs/*.json.log]
    LogFiles -->|Tail| Agent[Log Forwarder]
    Agent -->|Push| SIEM[Central SIEM]
```

## Log Files

| File | Purpose | SIEM Priority |
|------|---------|---------------|
| `backend/logs/audit.json.log` | Security and audit events | **Primary** - ingest this |
| `backend/logs/app.json.log` | General application logs | Secondary - for debugging |

> **Note**: Logs are written to `backend/logs/`, not `backend/app/logs/`.

## Schema Reference (Audit Log)

Every line is a valid JSON object with the following fields:

| Field | Type | Description | Always Present |
|-------|------|-------------|----------------|
| `timestamp` | string | ISO 8601 UTC timestamp | ✓ |
| `level` | string | Log level (usually `info` for audit) | ✓ |
| `event` | string | The action performed (e.g., `login`, `create`) | ✓ |
| `logger` | string | Source logger (always `audit` or `audit.*`) | ✓ |
| `request_id` | string | Unique UUID for the request | When available |
| `user_id` | integer | ID of the user performing the action | When authenticated |
| `client_ip` | string | IP address of the client | When available |
| `feature` | string | Feature area (usually `audit`) | ✓ |
| `actor_id` | integer | Same as user_id (for consistency) | When authenticated |
| `actor_name` | string | Display name of the actor | When authenticated |
| `entity_type` | string | Type of entity (risk, control, kri, user) | ✓ |
| `entity_id` | integer | ID of the affected entity | ✓ |
| `entity_name` | string | Display name of the entity | ✓ |
| `changes` | object | Field-level diff for updates | On UPDATE events |
| `description` | string | Human-readable description | ✓ |

## Log Rotation Configuration

Rotation settings are configured via the Admin Console or
`POST /api/v1/admin/logs/config`. The canonical
[audit file retention policy](../../docs/deployment/reference.md#audit-file-retention-policy)
defines disk sizing, override behavior and external archival requirements.

| Setting | Default | Description |
|---------|---------|-------------|
| `app_log_rotation_size_mb` | 10 | Application file rotation size (MiB) |
| `app_log_retention_count` | 10 | Number of application backup files |
| `audit_log_rotation_size_mb` | 50 | Audit file rotation size (MiB) |
| `audit_log_retention_count` | 30 | Number of audit backup files |

Size/count retention does not guarantee a number of days. Preserve any required
time window in the external SIEM/archive; database activity history is separate.

**When changes apply:**

- Saved settings apply immediately to the backend process handling the request.
- Restart all API workers and the scheduler to load saved settings everywhere.
- Startup reads persisted overrides; missing, non-integer or nonpositive values use the defaults.
- Rotated files are named `*.json.log.1`, `*.json.log.2`, etc.

## Integration Examples

### 1. Elastic Filebeat

Add this to your `filebeat.yml`:

```yaml
filebeat.inputs:
- type: filestream
  id: riskhub-audit
  paths:
    - /path/to/riskhub/backend/logs/audit.json.log
  parsers:
    - ndjson:
        keys_under_root: true
        overwrite_keys: true
        add_error_key: true
        message_key: event

output.elasticsearch:
  hosts: ["localhost:9200"]
  index: "riskhub-audit-%{+yyyy.MM.dd}"
```

### 2. Splunk Universal Forwarder

Add to `inputs.conf`:

```ini
[monitor:///path/to/riskhub/backend/logs/audit.json.log]
index = riskhub_audit
sourcetype = _json
```

### 3. Azure Log Analytics (via Filebeat)

```yaml
output.logstash:
  hosts: ["<logstash-host>:5044"]
# Or use the Azure monitor output
```

## Verification Script

RiskHub provides `backend/scripts/verify_audit_logs.py` to validate log integrity:

```bash
cd backend
python scripts/verify_audit_logs.py
```

With no argument, the script reads `backend/logs/audit.json.log` and
`backend/logs/app.json.log` as UTF-8, ignoring a byte-order mark at the start of a
line, and checks:
- ✓ Valid UTF-8 and JSON in the audit log, one JSON object per line
- ✓ Required SIEM fields present (`timestamp`, `level`, `event`, `logger`)
- ✓ Logger name is `audit` or `audit.*` in the audit log
- ✓ Log separation, in both directions: the app log holds no `audit` or `audit.*`
  entries, and the audit log holds only `audit` or `audit.*` entries. The check
  runs when either file exists, and judges only lines that are JSON objects with a
  string `logger`. Any other audit-log line is an error from the audit-log checks
  above. Any other app-log line (invalid UTF-8 or JSON, JSON nested too deeply, a
  non-object value, or a missing or non-string `logger`) is reported as a warning
  with its line number, because the app log has no schema contract; it does not
  change the exit code, and the separation check cannot see an audit entry on it.
- ⚠ Possible password, token or secret-key values, and a missing `request_id`,
  are reported as warnings and do not fail the run. A missing audit log is
  reported the same way.

Exit codes:

| Code | Meaning |
|------|---------|
| `0` | Every check passed (warnings allowed, including malformed app-log lines) |
| `1` | Verification errors in the audit log and no separation violation: invalid UTF-8 or JSON, JSON nested too deeply, a line that is not a JSON object, missing required fields (including `logger`), or a `logger` that is not a string |
| `2` | Log-separation violation: an `audit` or `audit.*` entry in the app log, or an audit-log entry whose `logger` names another logger. Takes precedence over `1` |

`python scripts/verify_audit_logs.py <file>` verifies that one file instead,
requiring the `audit` logger when the file name contains `audit`, and exits `0`
or `1`; it does not run the separation check.

## Security & Privacy

- Logs do NOT contain passwords or authentication tokens
- Failed login attempts use consistent messaging (no user existence disclosure)
- IP addresses are logged for forensic purposes
- Audit log entries are immutable (append-only in database)

## Troubleshooting

| Issue | Solution |
|-------|----------|
| Empty audit log | Check `backend/logs/` exists and is writable |
| Missing user_id | User was not authenticated for that request |
| Rotation differs between workers | Restart all API workers and the scheduler after saving config |
| Audit entries in app log | Check NonAuditFilter is configured |
