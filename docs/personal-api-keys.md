# Personal API Keys

Personal API keys let you access the Catalyst API programmatically for automation, scripts, and integrations.

## Quick Start

### 1. Create a Key

```bash
curl -X POST http://192.168.1.18:8000/api-keys \
  -H "Authorization: Bearer YOUR_JWT_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "my-script-key",
    "description": "Key for data sync script",
    "expires_in_days": 7
  }'
```

**Response:**
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "name": "my-script-key",
  "description": "Key for data sync script",
  "key_prefix": "pk_live_abc123def456",
  "api_key": "pk_live_abc123def456ghi789jkl012mno345pqr678stu901",
  "is_active": true,
  "expires_at": "2026-01-29T12:00:00Z",
  "created_at": "2026-01-22T12:00:00Z"
}
```

**Important:** Save the `api_key` value immediately. It is only shown once and cannot be retrieved again.

### 2. Use the Key

Include your key in the `X-API-Key` header:

```bash
curl http://192.168.1.18:8000/tables \
  -H "X-API-Key: pk_live_abc123def456ghi789jkl012mno345pqr678stu901"
```

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api-keys` | List all your keys |
| `POST` | `/api-keys` | Create a new key |
| `GET` | `/api-keys/{id}` | Get key details |
| `POST` | `/api-keys/{id}/rotate` | Rotate key (new secret) |
| `DELETE` | `/api-keys/{id}` | Revoke key |

## Creating Keys

### Request

```http
POST /api-keys
Content-Type: application/json
Authorization: Bearer <your-jwt-token>

{
  "name": "string (required, 2-100 chars)",
  "description": "string (optional)",
  "expires_in_days": 7
}
```

### Parameters

| Field | Type | Required | Default | Description |
|-------|------|----------|---------|-------------|
| `name` | string | Yes | - | Unique name for this key (alphanumeric, spaces, underscores, hyphens) |
| `description` | string | No | null | Optional description |
| `expires_in_days` | int or null | No | 7 | Days until expiration (1-365). Send `null` for a key that never expires. The UI offers 1, 7, 14, 30, 180 and 365 days, or Never. |

### Example: Create a 30-day key

```bash
curl -X POST http://192.168.1.18:8000/api-keys \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "monthly-report-key",
    "description": "For automated monthly reports",
    "expires_in_days": 30
  }'
```

### Example: Create a key that never expires

```bash
curl -X POST http://192.168.1.18:8000/api-keys \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "long-lived-integration",
    "expires_in_days": null
  }'
```

A non-expiring key has `"expires_at": null` in every response and stays valid
until it is revoked, rotated away, or the owner changes their password.

## Listing Keys

```bash
curl http://192.168.1.18:8000/api-keys \
  -H "Authorization: Bearer $TOKEN"
```

**Response:**
```json
{
  "keys": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "name": "my-script-key",
      "key_prefix": "pk_live_abc123def456",
      "is_active": true,
      "last_used_at": "2026-01-22T14:30:00Z",
      "expires_at": "2026-01-29T12:00:00Z",
      "created_at": "2026-01-22T12:00:00Z"
    }
  ],
  "total": 1,
  "max_allowed": 20
}
```

Note: The full API key is never returned after creation

## Rotating Keys

Rotation generates a new secret while keeping the same key ID and metadata. The old key immediately becomes invalid.

```bash
curl -X POST http://192.168.1.18:8000/api-keys/{key-id}/rotate \
  -H "Authorization: Bearer $TOKEN"
```

**Response:** Returns the new key (same format as creation).

**Use cases:**
- Key may have been exposed
- Periodic security rotation
- Sharing key with a new team member

## Revoking Keys

```bash
curl -X DELETE http://192.168.1.18:8000/api-keys/{key-id} \
  -H "Authorization: Bearer $TOKEN"
```

Returns `204 No Content` on success.

## Limits and Restrictions

| Limit | Value |
|-------|-------|
| Maximum active keys | 20 per user |
| Maximum expiration | 365 days, or never (`expires_in_days: null`) |
| Key name length | 2-100 characters |
| Key name characters | Alphanumeric, spaces, underscores, hyphens |

### Permission Restrictions

Personal API keys have restricted permissions compared to your regular account:

1. **No super admin access** - Even if your account is a super admin, your personal keys are not
2. **No user management** - The `user_management` module is always excluded
3. **Inherit other permissions** - All other permissions match your account

## Security

### Automatic Revocation

**All your personal API keys are revoked when you change your password, or when an administrator resets it.** This is a security measure to invalidate any potentially compromised keys. Connected applications (MCP sign-in) are disconnected at the same time.

The lake keys inside your running Foundry development containers act as you, so they are revoked too: stop and start a container to give it a new one. Application keys (`ak_live_`) are kept. They can only read the tables an application declares, or deploy models to one project, and revoking them would stop applications other people use.

### Rate Limiting

Personal API keys are rate limited:
- **60 requests per minute**
- **1,000 requests per hour**

Exceeding limits returns `429 Too Many Requests` with a `Retry-After` header.

### Audit Logging

All key operations are logged:
- `personal_key_created`
- `personal_key_rotated`
- `personal_key_revoked`
- `personal_key_expired`
- `personal_keys_revoked_password_change`

### Best Practices

1. **Use descriptive names** - Name keys by their purpose (e.g., "ci-pipeline-key", "data-sync-script")
2. **Set appropriate expiration** - Use shorter expirations for higher-risk use cases
3. **Rotate regularly** - Rotate keys periodically, especially for long-running integrations
4. **Don't share keys** - Create separate keys for each use case
5. **Store securely** - Use environment variables or secret managers, never commit to version control
6. **Monitor usage** - Check `last_used_at` to identify unused keys for cleanup

## Code Examples

### Python

```python
import requests

API_KEY = "pk_live_abc123..."
BASE_URL = "http://192.168.1.18:8000"

headers = {"X-API-Key": API_KEY}

# List tables
response = requests.get(f"{BASE_URL}/tables", headers=headers)
tables = response.json()

# Execute SQL query
response = requests.post(
    f"{BASE_URL}/query/sql",
    headers=headers,
    json={"sql": "SELECT * FROM baseball.bronze.batting LIMIT 10"}
)
data = response.json()
```

### JavaScript/Node.js

```javascript
const API_KEY = "pk_live_abc123...";
const BASE_URL = "http://192.168.1.18:8000";

const headers = { "X-API-Key": API_KEY };

// List tables
const response = await fetch(`${BASE_URL}/tables`, { headers });
const tables = await response.json();

// Execute SQL query
const queryResponse = await fetch(`${BASE_URL}/query/sql`, {
  method: "POST",
  headers: {
    ...headers,
    "Content-Type": "application/json",
  },
  body: JSON.stringify({
    sql: "SELECT * FROM baseball.bronze.batting LIMIT 10",
  }),
});
const data = await queryResponse.json();
```

### cURL in Scripts

```bash
#!/bin/bash
API_KEY="pk_live_abc123..."

# Query data and save to file
curl -s "http://192.168.1.18:8000/query/sql" \
  -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"sql": "SELECT * FROM baseball.bronze.batting LIMIT 100"}' \
  | jq '.data' > output.json
```

## Troubleshooting

### "Maximum 20 active API keys allowed"

You have reached the limit. Revoke an existing key before creating a new one:

```bash
# List keys to find one to revoke
curl http://192.168.1.18:8000/api-keys -H "Authorization: Bearer $TOKEN"

# Revoke the key
curl -X DELETE http://192.168.1.18:8000/api-keys/{key-id} \
  -H "Authorization: Bearer $TOKEN"
```

### "Invalid API key"

1. Verify the key is correct (check for copy/paste errors)
2. Check if the key has expired (`expires_at` field)
3. Check if the key was revoked
4. Ensure you're using `X-API-Key` header (not `Authorization`)

### "Rate limit exceeded"

Wait for the `Retry-After` period indicated in the response header, then retry.

### Key stopped working after password change

This is expected behavior. All personal API keys are revoked when you change your password or an administrator resets it. Create a new key afterwards, and stop and start any running Foundry development container.

### "Service accounts cannot manage personal API keys"

You're using a service account key (`sk_live_`) to call the `/api-keys` endpoint. Personal API key management requires JWT authentication, not API key authentication.

## Comparison: Personal vs Service Keys

| Feature | Personal Keys (`pk_live_`) | Service Keys (`sk_live_`) |
|---------|---------------------------|---------------------------|
| Created by | Any user (self-service) | Admins only |
| Max per user | 3 | Unlimited |
| Max expiration | 365 days or never | Unlimited |
| Super admin | Never | Configurable |
| user_management | Always excluded | Configurable |
| Password revocation | Yes | No |
| Use case | Personal automation | System integrations |
