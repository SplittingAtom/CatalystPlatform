# SAML 2.0 SSO Technical Specification

> **Superseded (2026-12-04).** Entra ID single sign-on is being built over OIDC instead: see
> [entra-sso-oidc.md](entra-sso-oidc.md) (Hadron spec 6faf6c44, CAT-297..304; CAT-32 was closed for this
> new direction). SAML stays out of scope. This document is kept for history.


**Status:** Proposed
**Date:** 2026-02-12
**GitHub Issue:** #67
**Depends On:** [Group-Based Role Assignment (GBAC)](./group-based-role-assignment.md)

---

## 1. Overview

### 1.1 Goals

1. Enable enterprise Single Sign-On (SSO) via SAML 2.0 identity providers (Okta, Microsoft Entra ID, Google Workspace, etc.)
2. Map IdP group claims to Catalyst GBAC groups for automatic permission inheritance
3. Support Just-In-Time (JIT) user provisioning on first SSO login
4. Maintain backward compatibility with existing email/password authentication

### 1.2 Scope

- **In Scope:** SAML 2.0 SP-initiated SSO, IdP-initiated SSO, group claim mapping, JIT provisioning, SSO provider CRUD, connection testing, admin UI
- **Out of Scope:** LDAP/AD direct integration, SCIM provisioning, OIDC/OAuth 2.0, Single Logout (SLO)

### 1.3 Background

Catalyst currently supports email/password authentication via Supabase GoTrue v2.143.0. GoTrue has native SAML 2.0 support that can be enabled via environment variables. The GBAC schema already includes `idp_id` and `idp_source` fields on the `users` and `groups` tables (added in the GBAC migration but unused today).

---

## 2. Architecture

### 2.1 SAML Flow Through the Stack

```
┌─────────────────────────────────────────────────────────────────────────┐
│                           BROWSER                                       │
│                                                                         │
│  1. User enters email domain          6. Browser follows redirect       │
│  2. UI detects SSO domain             7. GoTrue validates SAML response │
│  3. UI calls POST /auth/sso/initiate  8. GoTrue issues JWT             │
│                                        9. UI receives session via       │
│                                           redirect callback             │
└──────────┬──────────────────────────────────────────────┬───────────────┘
           │                                              │
           │ 3. POST /auth/sso/initiate                   │ 9. Redirect with
           │    {domain: "acme.com"}                      │    session tokens
           ▼                                              │
┌──────────────────────────────────┐                      │
│      PYTHON API (:8000)          │                      │
│                                  │                      │
│  /auth/sso/initiate              │                      │
│    → Looks up provider by domain │                      │
│    → Proxies to GoTrue SSO       │                      │
│    → Returns redirect URL        │                      │
│                                  │                      │
│  JWT middleware                   │                      │
│    → On SSO login, syncs user    │                      │
│    → Syncs group claims to GBAC  │                      │
└──────────┬───────────────────────┘                      │
           │                                              │
           │ 4. POST /sso/saml                            │
           ▼                                              │
┌──────────────────────────────────┐                      │
│      GOTRUE (:9999)              │                      │
│                                  │                      │
│  SAML SP implementation          │                      │
│    → Stores SSO provider config  │                      │
│    → Generates AuthnRequest      │                      │
│    → Returns redirect URL to IdP │◄─── 7. POST /sso/saml/acs
│    → Validates SAML Response     │        (SAML Response from IdP)
│    → Issues JWT with identity    │
│    → Redirects to UI callback    │────── 8. 302 → UI callback
└──────────────────────────────────┘
           │
           │ 5. 302 Redirect
           ▼
┌──────────────────────────────────┐
│      IDENTITY PROVIDER           │
│      (Okta, Entra ID, etc.)     │
│                                  │
│  6. User authenticates           │
│     IdP sends SAML Response      │
│     to GoTrue ACS URL            │
└──────────────────────────────────┘
```

### 2.2 Key Design Decisions

1. **SSO initiation proxied through Python API.** The UI calls `POST /auth/sso/initiate` on the Python API, which proxies to GoTrue's SAML endpoint. This avoids CORS issues (GoTrue is not directly accessible from the browser) and is consistent with the existing auth proxy pattern in `ui/src/lib/supabase/client.ts`.

2. **Dual-state provider storage.** SSO providers are registered in both GoTrue (for SAML protocol processing) and the Catalyst app database (for domain lookup, group mapping configuration, and UI display). GoTrue is the source of truth for SAML metadata; the Catalyst `sso_providers` table stores the GoTrue provider ID plus Catalyst-specific config (domain, display name, group mappings).

3. **Group sync on login only.** Group claim mapping is evaluated each time a user logs in via SSO. There is no periodic background sync. This keeps the implementation simple and avoids the need for a long-running sync process. The sync is triggered in the JWT validation middleware when the JWT contains SSO identity metadata.

4. **`sso_enabled` feature flag gates all SSO functionality.** When disabled, SSO endpoints return 404, the login page shows only email/password, and the Configurations SSO tab is hidden.

5. **Password login remains available.** Even for domains with SSO configured, users can still log in with email/password as a fallback. The login page shows both options. Administrators can manually disable password login for specific users if desired (by not setting a password in GoTrue).

---

## 3. Protocol Flows

### 3.1 SP-Initiated SSO (Primary Flow)

This is the standard flow where the user starts at the Catalyst login page.

```
Step  Actor          Action
─────────────────────────────────────────────────────────────────────
1     User           Enters email "alice@acme.com" on login page
2     UI             Extracts domain "acme.com", calls GET /auth/sso/domain/acme.com
3     Python API     Queries sso_providers WHERE domain = 'acme.com' AND is_active = true
4     Python API     Returns {sso_available: true, provider_name: "Acme Corp SSO"}
5     UI             Shows "Sign in with Acme Corp SSO" button
6     User           Clicks SSO button
7     UI             Calls POST /auth/sso/initiate {domain: "acme.com"}
8     Python API     Calls GoTrue POST /sso/saml {domain: "acme.com"}
9     GoTrue         Generates SAML AuthnRequest, returns redirect URL to IdP
10    Python API     Returns {url: "https://idp.acme.com/saml/sso?SAMLRequest=..."}
11    UI             Redirects browser to IdP URL (window.location.href = url)
12    User           Authenticates at IdP (password, MFA, etc.)
13    IdP            Sends SAML Response POST to GoTrue ACS URL
14    GoTrue         Validates signature, extracts identity + attributes
15    GoTrue         Creates/updates user in GoTrue auth.users
16    GoTrue         Issues JWT, redirects to UI callback URL with tokens
17    UI             Receives tokens via URL fragment, stores session
18    UI             Calls POST /auth/sync (as with normal login)
19    Python API     Syncs user to Catalyst DB, processes group claims
20    Python API     Returns CurrentUser with GBAC permissions
```

### 3.2 IdP-Initiated SSO

The user starts at the identity provider portal and clicks the Catalyst app tile.

```
Step  Actor          Action
─────────────────────────────────────────────────────────────────────
1     User           Clicks "Catalyst" tile in IdP portal
2     IdP            Sends unsolicited SAML Response to GoTrue ACS URL
3     GoTrue         Validates SAML Response (IdP must be registered)
4     GoTrue         Creates/updates user, issues JWT
5     GoTrue         Redirects to UI with tokens
6-8   (same as steps 17-20 in SP-initiated flow)
```

### 3.3 Group Claim Sync Flow

Triggered during step 19 of the SP-initiated flow. The JWT from GoTrue contains `app_metadata.provider` and `app_metadata.providers` fields identifying the SSO provider. The raw SAML assertion attributes are available in the user's `raw_app_meta_data` in GoTrue's `auth.users` table.

```
Step  Actor          Action
─────────────────────────────────────────────────────────────────────
1     Middleware     Detects user authenticated via SSO (provider != "email")
2     Middleware     Fetches user's identity from GoTrue admin API
3     Middleware     Extracts group claim attribute from identity_data
4     Middleware     Queries sso_group_mappings for the provider
5     Middleware     For each IdP group in the claim:
                       a. Looks up mapping → Catalyst group
                       b. If auto_create_group and no mapping, creates group
                       c. Adds user to mapped Catalyst group
6     Middleware     Removes user from Catalyst groups that:
                       a. Are IdP-managed (is_idp_managed = true)
                       b. Are mapped to this provider
                       c. Were NOT in the current claim
7     Middleware     Logs SSO_GROUP_SYNC audit event
```

---

## 4. Data Model

### 4.1 New Tables

#### `sso_providers`

Stores SSO provider configuration in the Catalyst app database. Each row corresponds to a SAML IdP registered in GoTrue.

```sql
CREATE TABLE IF NOT EXISTS sso_providers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    gotrue_provider_id UUID NOT NULL UNIQUE,       -- ID from GoTrue's saml_providers table
    name VARCHAR(255) NOT NULL,                     -- Display name (e.g., "Acme Corp SSO")
    domain VARCHAR(255) NOT NULL UNIQUE,            -- Email domain (e.g., "acme.com")
    metadata_url TEXT,                              -- IdP metadata URL (for auto-refresh)
    metadata_xml TEXT,                              -- Raw IdP metadata XML
    entity_id VARCHAR(500),                         -- IdP entity ID
    group_claim_attribute VARCHAR(255)
        DEFAULT 'groups',                           -- SAML attribute containing group names
    auto_create_groups BOOLEAN DEFAULT FALSE,       -- Auto-create unmapped groups
    is_active BOOLEAN DEFAULT TRUE,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
```

#### `sso_group_mappings`

Maps IdP group names from SAML assertions to Catalyst GBAC groups.

```sql
CREATE TABLE IF NOT EXISTS sso_group_mappings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id UUID NOT NULL REFERENCES sso_providers(id) ON DELETE CASCADE,
    idp_group_name VARCHAR(255) NOT NULL,           -- Group name from SAML assertion
    catalyst_group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_provider_idp_group UNIQUE (provider_id, idp_group_name)
);
```

### 4.2 New Audit Event Types

Added to the `audit_event_type` enum:

| Value | Description |
|-------|-------------|
| `sso_login` | User authenticated via SSO |
| `sso_provider_created` | SSO provider was configured |
| `sso_provider_updated` | SSO provider settings changed |
| `sso_provider_deleted` | SSO provider was removed |
| `sso_group_sync` | User's groups were synced from SSO claims |
| `sso_connection_test` | Admin tested SSO connection |

### 4.3 New Feature Flag

| Key | Default | Description |
|-----|---------|-------------|
| `sso_enabled` | `false` | Gates all SSO functionality. When disabled, SSO endpoints return 404, login page shows only email/password, and Configurations SSO tab is hidden. |

### 4.4 Existing Table Changes

**None required.** The `users` and `groups` tables already have `idp_id` and `idp_source` columns from the GBAC migration (`docker/supabase/init/04-gbac-migration.sql`). These will be populated during SSO group sync:

- `users.idp_id` = SAML NameID
- `users.idp_source` = SSO provider name (e.g., "okta", "azure_ad")
- `groups.idp_id` = IdP group name
- `groups.idp_source` = SSO provider name
- `groups.is_idp_managed` = `true` for groups created/managed via SSO

---

## 5. API Endpoints

All SSO endpoints are under `/auth/sso/` and require the `sso_enabled` feature flag to be `true`. Admin endpoints require `user_management:contributor` access.

### 5.1 SSO Initiation (Public)

#### `POST /auth/sso/initiate`

Initiates SSO login by proxying to GoTrue's SAML endpoint.

**Request:**
```json
{
  "domain": "acme.com"
}
```

**Response (200):**
```json
{
  "url": "https://idp.acme.com/saml/sso?SAMLRequest=..."
}
```

**Errors:**
- `400` - Domain not provided
- `404` - No active SSO provider for domain, or `sso_enabled` flag is off
- `503` - GoTrue unavailable

**Implementation:** Proxies to `POST {GOTRUE_URL}/sso/saml` with `{"domain": "acme.com"}`, extracts the redirect URL from GoTrue's response, and returns it to the UI.

#### `GET /auth/sso/domain/{domain}`

Checks if SSO is available for a given email domain.

**Response (200):**
```json
{
  "sso_available": true,
  "provider_name": "Acme Corp SSO"
}
```

**Response (200, no SSO):**
```json
{
  "sso_available": false
}
```

### 5.2 SSO Provider Management (Admin)

#### `GET /auth/sso/providers`

Lists all configured SSO providers.

**Response (200):**
```json
{
  "providers": [
    {
      "id": "uuid",
      "name": "Acme Corp SSO",
      "domain": "acme.com",
      "entity_id": "https://idp.acme.com/saml/metadata",
      "group_claim_attribute": "groups",
      "auto_create_groups": false,
      "is_active": true,
      "mapping_count": 5,
      "created_at": "2026-02-12T10:00:00Z"
    }
  ],
  "total": 1
}
```

#### `POST /auth/sso/providers`

Creates a new SSO provider. Registers the IdP in both GoTrue and the Catalyst database.

**Request:**
```json
{
  "name": "Acme Corp SSO",
  "domain": "acme.com",
  "metadata_url": "https://idp.acme.com/saml/metadata",
  "metadata_xml": null,
  "group_claim_attribute": "groups",
  "auto_create_groups": false
}
```

One of `metadata_url` or `metadata_xml` must be provided. If `metadata_url` is provided, the API fetches the XML from the URL.

**Response (201):** Full provider object including generated `id` and `gotrue_provider_id`.

**Implementation flow:**
1. Validate domain is not already registered
2. Fetch metadata XML from URL (if `metadata_url` provided)
3. Register provider in GoTrue via `POST {GOTRUE_URL}/admin/sso/providers` with service key
4. Store provider in `sso_providers` table with GoTrue's returned provider ID
5. Log `sso_provider_created` audit event

#### `PUT /auth/sso/providers/{provider_id}`

Updates an existing SSO provider.

**Request:** Same fields as create (all optional).

**Response (200):** Updated provider object.

#### `DELETE /auth/sso/providers/{provider_id}`

Deletes an SSO provider from both GoTrue and the Catalyst database.

**Response (204):** No content.

**Implementation:** Deletes from GoTrue first (`DELETE {GOTRUE_URL}/admin/sso/providers/{gotrue_id}`), then from `sso_providers` (cascades to `sso_group_mappings`).

#### `POST /auth/sso/providers/{provider_id}/test`

Tests the SSO connection by validating the IdP metadata.

**Request:** Empty body.

**Response (200):**
```json
{
  "success": true,
  "entity_id": "https://idp.acme.com/saml/metadata",
  "sso_url": "https://idp.acme.com/saml/sso",
  "certificate_expires_at": "2027-06-15T00:00:00Z",
  "attributes": ["email", "firstName", "lastName", "groups"]
}
```

**Response (200, failure):**
```json
{
  "success": false,
  "error": "Certificate has expired",
  "details": "IdP certificate expired on 2025-12-01T00:00:00Z"
}
```

### 5.3 Group Mapping Management (Admin)

#### `GET /auth/sso/providers/{provider_id}/mappings`

Lists group mappings for a provider.

**Response (200):**
```json
{
  "mappings": [
    {
      "id": "uuid",
      "idp_group_name": "Engineering",
      "catalyst_group_id": "uuid",
      "catalyst_group_name": "Data Engineers",
      "created_at": "2026-02-12T10:00:00Z"
    }
  ],
  "total": 5
}
```

#### `POST /auth/sso/providers/{provider_id}/mappings`

Creates a new group mapping.

**Request:**
```json
{
  "idp_group_name": "Engineering",
  "catalyst_group_id": "uuid-of-data-engineers-group"
}
```

**Response (201):** Created mapping object.

#### `DELETE /auth/sso/providers/{provider_id}/mappings/{mapping_id}`

Deletes a group mapping.

**Response (204):** No content.

### 5.4 SP Metadata (Public when SSO enabled)

#### `GET /auth/sso/metadata`

Returns the Catalyst SP metadata for configuring the IdP.

**Response (200, XML):**
```xml
<?xml version="1.0"?>
<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata"
    entityID="http://192.168.1.18:9999/sso/saml/metadata">
  <md:SPSSODescriptor ...>
    <md:AssertionConsumerService
        Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
        Location="http://192.168.1.18:9999/sso/saml/acs" />
  </md:SPSSODescriptor>
</md:EntityDescriptor>
```

**Implementation:** Proxies GoTrue's `GET /sso/saml/metadata` endpoint.

---

## 6. GoTrue Configuration

### 6.1 Environment Variables

The following environment variables must be added to the `supabase-auth` service in `docker-compose.system.yml`:

```yaml
supabase-auth:
  environment:
    # ... existing config ...

    # SAML SSO (enable when sso_enabled feature flag is true)
    GOTRUE_SAML_ENABLED: ${SAML_ENABLED:-false}

    # RSA private key for SAML signing (PEM format, base64-encoded)
    # Generate with: openssl genrsa -out saml.key 2048 && base64 -w0 saml.key
    GOTRUE_SAML_PRIVATE_KEY: ${SAML_PRIVATE_KEY:-}

    # External URL must be accessible by IdP for ACS callbacks
    API_EXTERNAL_URL: ${SUPABASE_URL:-http://${PLATFORM_URL:-192.168.1.18}:9999}
```

### 6.2 RSA Key Generation

An RSA private key is required for signing SAML requests. This key should be generated once and stored securely.

```bash
# Generate RSA private key
openssl genrsa -out saml.key 2048

# Extract public certificate (for IdP configuration)
openssl req -new -x509 -key saml.key -out saml.crt -days 3650 \
  -subj "/CN=Catalyst SAML SP"

# Base64 encode the private key for the environment variable
SAML_PRIVATE_KEY=$(base64 -w0 saml.key)
```

### 6.3 GoTrue Admin API for SSO

GoTrue v2.143.0 exposes these admin endpoints (called by the Python API with the service key):

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/admin/sso/providers` | `GET` | List SAML providers |
| `/admin/sso/providers` | `POST` | Register SAML provider |
| `/admin/sso/providers/{id}` | `GET` | Get provider details |
| `/admin/sso/providers/{id}` | `PUT` | Update provider |
| `/admin/sso/providers/{id}` | `DELETE` | Remove provider |
| `/sso/saml` | `POST` | Initiate SSO (returns redirect URL) |
| `/sso/saml/acs` | `POST` | Assertion Consumer Service (IdP callback) |
| `/sso/saml/metadata` | `GET` | SP metadata XML |

---

## 7. UI Changes

### 7.1 Login Page (`ui/src/app/login/page.tsx`)

#### Domain Detection

When the user types an email address, the UI extracts the domain and checks for SSO availability:

```
┌──────────────────────────────────────────────────────────────┐
│                      Sign in                                  │
│                                                              │
│  Email                                                       │
│  ┌────────────────────────────────────┐                      │
│  │ alice@acme.com                     │                      │
│  └────────────────────────────────────┘                      │
│                                                              │
│  ┌────────────────────────────────────┐                      │
│  │  🔒 Sign in with Acme Corp SSO    │  ← Appears when     │
│  └────────────────────────────────────┘    domain detected   │
│                                                              │
│  ──────────── or continue with password ──────────────       │
│                                                              │
│  Password                                                    │
│  ┌────────────────────────────────────┐                      │
│  │ ••••••••                           │                      │
│  └────────────────────────────────────┘                      │
│                                                              │
│  ┌────────────────────────────────────┐                      │
│  │          Sign in                   │                      │
│  └────────────────────────────────────┘                      │
└──────────────────────────────────────────────────────────────┘
```

**Behavior:**
- Domain detection is debounced (300ms) after the email input changes
- Calls `GET /auth/sso/domain/{domain}` to check SSO availability
- If SSO is available, shows a prominent "Sign in with {provider_name} SSO" button above the password field
- The divider text "or continue with password" separates the two auth methods
- Clicking the SSO button calls `POST /auth/sso/initiate` and redirects the browser

#### SSO Callback

After GoTrue processes the SAML response, it redirects to the UI with tokens in the URL fragment. The existing Supabase JS client handles this automatically via `onAuthStateChange`. No new callback page is needed.

### 7.2 Auth Provider (`ui/src/components/auth/auth-provider.tsx`)

New additions to the auth context:

```typescript
interface AuthContextType {
  // ... existing fields ...
  ssoEnabled: boolean;              // Whether SSO feature flag is on
  ssoDomains: string[];             // Cached list of SSO domains (from /auth/status)
  loginWithSSO: (domain: string) => Promise<{ error?: string }>;
}
```

**`loginWithSSO` implementation:**
```typescript
const loginWithSSO = useCallback(async (domain: string): Promise<{ error?: string }> => {
  try {
    const response = await fetch(`${API_URL}/auth/sso/initiate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain }),
    });

    if (!response.ok) {
      const data = await response.json();
      return { error: data.detail || "SSO initiation failed" };
    }

    const { url } = await response.json();
    window.location.href = url;  // Redirect to IdP
    return {};
  } catch {
    return { error: "Failed to initiate SSO login" };
  }
}, []);
```

### 7.3 Auth Status Endpoint

The `GET /auth/status` endpoint is extended to include SSO information:

```json
{
  "enabled": true,
  "supabase_url": "http://192.168.1.18:9999",
  "sso_enabled": true,
  "sso_domains": ["acme.com", "example.org"]
}
```

This allows the login page to know about SSO without additional API calls for known domains.

### 7.4 Configurations Page — SSO Tab

A new "SSO" tab is added to `ui/src/app/configurations/page.tsx` alongside the existing tabs (Storage, Catalog, Databases, Reactors, etc.).

```
┌──────────────────────────────────────────────────────────────┐
│ Storage | Catalog | Databases | ... | Security | SSO         │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  SSO Providers                                    [+ Add]    │
│  ─────────────────────────────────────────────────────────   │
│                                                              │
│  ┌────────────────────────────────────────────────────────┐  │
│  │  Acme Corp SSO                          Active  [...]  │  │
│  │  Domain: acme.com                                      │  │
│  │  Entity ID: https://idp.acme.com/...                   │  │
│  │  Mappings: 5 groups                                    │  │
│  └────────────────────────────────────────────────────────┘  │
│                                                              │
│  SP Metadata                                                 │
│  ─────────────────────────────────────────────────────────   │
│  Entity ID: http://192.168.1.18:9999/sso/saml/metadata      │
│  ACS URL: http://192.168.1.18:9999/sso/saml/acs             │
│  [Download SP Metadata XML]                                  │
│                                                              │
└──────────────────────────────────────────────────────────────┘
```

#### Provider CRUD Dialog

Adding or editing a provider opens a dialog:

```
┌──────────────────────────────────────────────────────────────┐
│  Add SSO Provider                                     [X]    │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  Provider Name                                               │
│  ┌────────────────────────────────────┐                      │
│  │ Acme Corp SSO                      │                      │
│  └────────────────────────────────────┘                      │
│                                                              │
│  Email Domain                                                │
│  ┌────────────────────────────────────┐                      │
│  │ acme.com                           │                      │
│  └────────────────────────────────────┘                      │
│                                                              │
│  IdP Metadata                                                │
│  ( ) Metadata URL  ( ) Upload XML                            │
│  ┌────────────────────────────────────┐                      │
│  │ https://idp.acme.com/saml/metadata │                      │
│  └────────────────────────────────────┘                      │
│                                                              │
│  Group Claim Attribute                                       │
│  ┌────────────────────────────────────┐                      │
│  │ groups                             │                      │
│  └────────────────────────────────────┘                      │
│                                                              │
│  [ ] Auto-create groups for unmapped claims                  │
│                                                              │
│  [Test Connection]          [Cancel]  [Save]                 │
└──────────────────────────────────────────────────────────────┘
```

#### Group Mapping Panel

Expanding a provider shows the group mapping configuration:

```
┌──────────────────────────────────────────────────────────────┐
│  Group Mappings for Acme Corp SSO             [+ Add Mapping]│
│  ─────────────────────────────────────────────────────────   │
│                                                              │
│  IdP Group              →    Catalyst Group          Action  │
│  ──────────────────────────────────────────────────────────  │
│  Engineering            →    Data Engineers            [X]   │
│  Analytics              →    Business Analysts         [X]   │
│  DevOps                 →    Platform Administrators   [X]   │
│  Compliance             →    Log Auditors              [X]   │
│  Data Science           →    Data Scientists           [X]   │
│                                                              │
└──────────────────────────────────────────────────────────────┘
```

### 7.5 Supabase JS Client (`ui/src/lib/supabase/client.ts`)

The existing custom `createProxyFetch()` in the Supabase client does not need changes for SSO. The SSO flow is redirect-based (browser navigates to IdP), not API-based. The Supabase JS client automatically picks up the session from the redirect callback URL fragment.

However, SSO initiation does not go through the Supabase JS client at all — it goes through a direct `fetch()` call to `POST /auth/sso/initiate`. This is because the Supabase JS `signInWithSSO()` method would try to call GoTrue directly, which has CORS restrictions.

---

## 8. Group Claim Mapping

### 8.1 How SAML Group Claims Work

Identity providers can include group membership in the SAML assertion as an attribute. The attribute name varies by IdP:

| IdP | Typical Attribute Name |
|-----|----------------------|
| Microsoft Entra ID | `http://schemas.microsoft.com/ws/2008/06/identity/claims/groups` (GUIDs) or custom `groups` attribute |
| Okta | `groups` (configurable) |
| Google Workspace | `groups` (via custom attributes) |

The `group_claim_attribute` field on `sso_providers` specifies which SAML attribute contains the group list for that provider.

### 8.2 Sync Algorithm

When a user logs in via SSO, the middleware runs this algorithm:

```python
def sync_sso_groups(user_id: UUID, provider_id: UUID, idp_groups: list[str]):
    """Sync a user's group membership based on SSO claims."""

    # 1. Get all mappings for this provider
    mappings = get_group_mappings(provider_id)

    # 2. Get provider config
    provider = get_sso_provider(provider_id)

    # 3. Determine target groups
    target_group_ids = set()
    for idp_group_name in idp_groups:
        # Check if there's a mapping
        mapping = find_mapping(mappings, idp_group_name)
        if mapping:
            target_group_ids.add(mapping.catalyst_group_id)
        elif provider.auto_create_groups:
            # Auto-create a new Catalyst group
            new_group = create_group(
                name=f"{idp_group_name} (SSO)",
                idp_id=idp_group_name,
                idp_source=provider.name,
                is_idp_managed=True,
            )
            # Also create the mapping
            create_mapping(provider_id, idp_group_name, new_group.id)
            target_group_ids.add(new_group.id)

    # 4. Get user's current IdP-managed groups for this provider
    current_idp_groups = get_user_idp_managed_groups(user_id, provider.name)

    # 5. Add user to new groups
    groups_to_add = target_group_ids - current_idp_groups
    for group_id in groups_to_add:
        add_user_to_group(user_id, group_id)

    # 6. Remove user from groups no longer in the claim
    groups_to_remove = current_idp_groups - target_group_ids
    for group_id in groups_to_remove:
        remove_user_from_group(user_id, group_id)

    # 7. Audit log
    log_audit(SSO_GROUP_SYNC, user_id, details={
        "provider": provider.name,
        "idp_groups": idp_groups,
        "added": list(groups_to_add),
        "removed": list(groups_to_remove),
    })
```

### 8.3 JIT User Provisioning

When a user authenticates via SSO for the first time:

1. GoTrue creates the user in `auth.users` (standard GoTrue behavior)
2. The Catalyst JWT middleware calls `sync_from_supabase()` (existing code path in `api/middleware/auth.py:394-405`)
3. This creates the user in `users` table with `idp_source` set to the provider name
4. Group claim sync runs, adding the user to appropriate groups
5. The user inherits permissions through GBAC group membership

No pre-provisioning is required. Users are created on first login.

---

## 9. Audit & Observability

### 9.1 New Audit Events

All SSO-related actions are logged to the `auth_audit_log` table with event types listed in section 4.2.

Example audit log entries:

```json
// SSO login
{"event_type": "sso_login", "user_id": "uuid", "details": {"provider": "Acme Corp SSO", "domain": "acme.com"}}

// Group sync
{"event_type": "sso_group_sync", "user_id": "uuid", "details": {
  "provider": "Acme Corp SSO",
  "idp_groups": ["Engineering", "Analytics"],
  "groups_added": ["Data Engineers"],
  "groups_removed": []
}}

// Provider created
{"event_type": "sso_provider_created", "user_id": "admin-uuid", "details": {"provider_name": "Acme Corp SSO", "domain": "acme.com"}}
```

### 9.2 Prometheus Metrics

New metrics exposed at `/metrics`:

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_sso_logins_total` | Counter | `provider`, `status` | SSO login attempts (success/failure) |
| `catalyst_sso_group_syncs_total` | Counter | `provider` | Group sync operations |
| `catalyst_sso_providers_active` | Gauge | - | Number of active SSO providers |

---

## 10. Security Considerations

### 10.1 Domain Ownership Verification

SSO providers are configured by administrators only (`user_management:contributor`). There is no automated domain verification. Administrators must verify they control the domain before configuring SSO. The admin guide provides instructions for this.

### 10.2 Certificate Rotation

IdP certificates expire and need rotation. The connection test endpoint (`POST /auth/sso/providers/{id}/test`) reports the certificate expiration date. Administrators should monitor this and update the metadata before expiration. If `metadata_url` is configured, updating the provider refreshes the certificate from the URL.

### 10.3 Mixed Authentication

Users on SSO domains can still use email/password as a fallback. This is intentional for:
- Break-glass access when the IdP is down
- Initial admin setup before SSO is configured
- Service accounts (which use API keys, not SSO)

### 10.4 Session Handling

SSO sessions use the same JWT mechanism as email/password sessions. Token expiry is controlled by `GOTRUE_JWT_EXP` (default 3600 seconds). Token refresh works the same way via the existing `POST /auth/refresh` endpoint.

### 10.5 Single Logout (SLO) — Not Supported

SAML Single Logout is not implemented in this phase. When a user logs out of Catalyst, they are logged out of Catalyst only (local session destroyed). They remain authenticated at the IdP. This is consistent with how most SaaS applications handle SAML logout.

### 10.6 SAML Response Validation

GoTrue handles all SAML response validation including:
- XML signature verification
- Audience restriction checking
- NotBefore/NotOnOrAfter time validation
- Replay attack prevention (InResponseTo tracking)

The Python API does not parse or validate SAML assertions directly.

---

## 11. Implementation Phases

### Phase 1: GoTrue Configuration & Database Schema

**Goal:** Enable SAML in GoTrue and create the database tables.

**Files to create:**
- `docker/supabase/migrations/add_sso_tables.sql` — New tables and audit event types

**Files to modify:**
- `docker-compose.system.yml` — Add SAML environment variables to `supabase-auth`
- `.env.example` — Add `SAML_ENABLED` and `SAML_PRIVATE_KEY` variables
- `models/auth.py` — Add new `AuditEventType` values

### Phase 2: SSO Provider CRUD API

**Goal:** Build the admin API for managing SSO providers and group mappings.

**Files to create:**
- `api/routes/sso.py` — SSO route handlers
- `core/sso_repository.py` — Database operations for `sso_providers` and `sso_group_mappings`
- `models/sso.py` — Pydantic models for SSO request/response types

**Files to modify:**
- `api/main.py` — Register SSO router
- `api/middleware/auth.py` — Add SSO endpoints to `PUBLIC_ENDPOINTS` (for `/auth/sso/initiate` and `/auth/sso/domain/`)
- `api/routes/auth.py` — Extend `GET /auth/status` to include `sso_enabled` and `sso_domains`
- `config/settings.py` — Add `sso_enabled` flag check helper

### Phase 3: SSO Login Flow

**Goal:** Implement the SSO initiation proxy and callback handling.

**Files to modify:**
- `api/routes/sso.py` — Add `POST /auth/sso/initiate` and `GET /auth/sso/metadata`
- `core/supabase_client.py` — Add methods for GoTrue SSO admin API calls

### Phase 4: Group Claim Sync

**Goal:** Implement automatic group mapping on SSO login.

**Files to create:**
- `core/sso_group_sync.py` — Group claim sync algorithm

**Files to modify:**
- `api/middleware/auth.py` — Trigger group sync after SSO JWT validation
- `core/auth_repository.py` — Add methods for IdP-managed group queries

### Phase 5: Login Page UI

**Goal:** Add SSO support to the login page.

**Files to create:**
- `ui/src/lib/sso-api.ts` — SSO API client functions

**Files to modify:**
- `ui/src/app/login/page.tsx` — Domain detection, SSO button, redirect flow
- `ui/src/components/auth/auth-provider.tsx` — Add `loginWithSSO`, `ssoEnabled`, `ssoDomains`
- `ui/src/types/auth.ts` — Extend `AuthContextType` and `AuthStatus`

### Phase 6: Admin UI

**Goal:** Build the SSO configuration tab in the Configurations page.

**Files to create:**
- `ui/src/components/sso/sso-providers-tab.tsx` — Main SSO tab component
- `ui/src/components/sso/sso-provider-dialog.tsx` — Add/edit provider dialog
- `ui/src/components/sso/sso-group-mappings.tsx` — Group mapping panel
- `ui/src/components/sso/sso-sp-metadata.tsx` — SP metadata display
- `ui/src/components/sso/sso-connection-test.tsx` — Connection test results
- `ui/src/types/sso.ts` — SSO TypeScript types

**Files to modify:**
- `ui/src/app/configurations/page.tsx` — Add SSO tab

---

## 12. File Inventory

### 12.1 New Files (~19)

| File | Purpose |
|------|---------|
| `docker/supabase/migrations/add_sso_tables.sql` | Database migration |
| `api/routes/sso.py` | SSO route handlers |
| `core/sso_repository.py` | SSO database operations |
| `core/sso_group_sync.py` | Group claim sync algorithm |
| `models/sso.py` | SSO Pydantic models |
| `ui/src/lib/sso-api.ts` | SSO API client |
| `ui/src/types/sso.ts` | SSO TypeScript types |
| `ui/src/components/sso/sso-providers-tab.tsx` | SSO config tab |
| `ui/src/components/sso/sso-provider-dialog.tsx` | Provider CRUD dialog |
| `ui/src/components/sso/sso-group-mappings.tsx` | Group mapping panel |
| `ui/src/components/sso/sso-sp-metadata.tsx` | SP metadata display |
| `ui/src/components/sso/sso-connection-test.tsx` | Connection test UI |
| `docs/specs/saml-sso-spec.md` | This specification |
| `docs/specs/saml-sso-migration.md` | Migration specification |
| `docs/specs/saml-sso-admin-guide.md` | Admin setup guide |

### 12.2 Modified Files (~14)

| File | Changes |
|------|---------|
| `docker-compose.system.yml` | Add `GOTRUE_SAML_ENABLED`, `GOTRUE_SAML_PRIVATE_KEY` env vars |
| `.env.example` | Add `SAML_ENABLED`, `SAML_PRIVATE_KEY` |
| `api/main.py` | Register SSO router |
| `api/routes/auth.py` | Extend `/auth/status` response |
| `api/middleware/auth.py` | Add SSO endpoints to public list, trigger group sync |
| `config/settings.py` | Add `is_sso_enabled()` helper |
| `core/supabase_client.py` | Add GoTrue SSO admin API methods |
| `core/auth_repository.py` | Add IdP-managed group query methods |
| `models/auth.py` | Add SSO audit event types |
| `ui/src/app/login/page.tsx` | Domain detection, SSO button |
| `ui/src/components/auth/auth-provider.tsx` | Add `loginWithSSO`, `ssoEnabled` |
| `ui/src/types/auth.ts` | Extend `AuthContextType`, `AuthStatus` |
| `ui/src/app/configurations/page.tsx` | Add SSO tab |
| `docs/authentication.md` | Add SSO section |
