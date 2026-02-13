# SAML 2.0 SSO Admin Setup Guide

**Status:** Proposed
**Date:** 2026-02-12
**Parent Spec:** [SAML SSO Technical Specification](./saml-sso-spec.md)

---

## 1. Prerequisites

Before configuring SSO, ensure the following are in place:

### 1.1 SAML Enabled in GoTrue

The GoTrue container must have SAML support enabled. Verify these environment variables are set in `docker-compose.system.yml` (or `.env`):

```bash
SAML_ENABLED=true
SAML_PRIVATE_KEY=<base64-encoded-RSA-private-key>
```

To generate the RSA key pair:

```bash
# Generate private key
openssl genrsa -out saml.key 2048

# Generate self-signed certificate (for IdP configuration)
openssl req -new -x509 -key saml.key -out saml.crt -days 3650 \
  -subj "/CN=Catalyst SAML SP"

# Base64-encode the private key for the environment variable
echo "SAML_PRIVATE_KEY=$(base64 -w0 saml.key)" >> .env
```

After updating the environment, restart the GoTrue container:

```bash
docker compose restart supabase-auth
```

### 1.2 Feature Flag Enabled

Enable the `sso_enabled` feature flag via the Configurations page (Feature Flags tab) or API:

```bash
curl -X POST http://192.168.1.18:8000/config/v2/flags/sso_enabled/toggle \
  -H "Authorization: Bearer <admin-token>"
```

### 1.3 Authentication Enabled

SSO requires the base `auth_enabled` feature flag to be `true`. SSO adds an additional authentication method alongside email/password.

---

## 2. Catalyst SP Metadata

When configuring your IdP, you need the following information from Catalyst's Service Provider (SP):

| Field | Value |
|-------|-------|
| **Entity ID** | `http://<PLATFORM_URL>:9999/sso/saml/metadata` |
| **ACS URL** | `http://<PLATFORM_URL>:9999/sso/saml/acs` |
| **ACS Binding** | `urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST` |
| **NameID Format** | `urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress` |
| **Sign Requests** | Yes (using the RSA key configured above) |

Replace `<PLATFORM_URL>` with your Catalyst instance URL (e.g., `192.168.1.18` or `catalyst.example.com`).

You can download the SP metadata XML from:
- **UI:** Configurations > SSO tab > "Download SP Metadata XML" button
- **API:** `GET http://<PLATFORM_URL>:8000/auth/sso/metadata`

---

## 3. IdP Setup: Microsoft Entra ID (Azure AD)

### 3.1 Create Enterprise Application

1. Sign in to the [Microsoft Entra admin center](https://entra.microsoft.com)
2. Navigate to **Identity** > **Applications** > **Enterprise applications**
3. Click **New application** > **Create your own application**
4. Enter name: **Catalyst Data Platform**
5. Select **Integrate any other application you don't find in the gallery (Non-gallery)**
6. Click **Create**

### 3.2 Configure SAML SSO

1. In the application, go to **Single sign-on** > **SAML**
2. In **Basic SAML Configuration**, click **Edit**:

| Field | Value |
|-------|-------|
| Identifier (Entity ID) | `http://<PLATFORM_URL>:9999/sso/saml/metadata` |
| Reply URL (ACS URL) | `http://<PLATFORM_URL>:9999/sso/saml/acs` |
| Sign on URL | `http://<PLATFORM_URL>:3000/login` |
| Relay State | *(leave empty)* |

3. Click **Save**

### 3.3 Configure Attributes & Claims

Click **Edit** on **Attributes & Claims**:

| Claim Name | Source Attribute | Description |
|------------|------------------|-------------|
| `http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress` | `user.mail` | User email (required) |
| `http://schemas.xmlsoap.org/ws/2005/05/identity/claims/givenname` | `user.givenname` | First name |
| `http://schemas.xmlsoap.org/ws/2005/05/identity/claims/surname` | `user.surname` | Last name |
| `groups` | *(see below)* | Group membership |

### 3.4 Configure Group Claims

1. In **Attributes & Claims**, click **Add a group claim**
2. Select **Security groups** (or **Groups assigned to the application** for filtering)
3. Under **Source attribute**, select **Cloud-only group display names**
   - This sends human-readable group names instead of Azure Object IDs
4. Under **Advanced options**:
   - Check **Customize the name of the group claim**
   - Set **Name** to `groups`
5. Click **Save**

### 3.5 Assign Users and Groups

1. Go to **Users and groups** in the enterprise application
2. Click **Add user/group**
3. Assign the users and groups that should have access to Catalyst

### 3.6 Get IdP Metadata

1. In the **SAML Signing Certificate** section, copy the **App Federation Metadata Url**
   - Example: `https://login.microsoftonline.com/<tenant-id>/federationmetadata/2007-06/federationmetadata.xml?appid=<app-id>`
2. Use this as the `metadata_url` when creating the SSO provider in Catalyst

### 3.7 Register in Catalyst

Via the Configurations > SSO tab or API:

```bash
curl -X POST http://192.168.1.18:8000/auth/sso/providers \
  -H "Authorization: Bearer <admin-token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Microsoft Entra ID",
    "domain": "yourcompany.com",
    "metadata_url": "https://login.microsoftonline.com/<tenant-id>/federationmetadata/2007-06/federationmetadata.xml?appid=<app-id>",
    "group_claim_attribute": "groups"
  }'
```

---

## 4. IdP Setup: Okta

### 4.1 Create SAML Application

1. Sign in to the [Okta Admin Console](https://admin.okta.com)
2. Navigate to **Applications** > **Applications** > **Create App Integration**
3. Select **SAML 2.0**, click **Next**
4. Enter app name: **Catalyst Data Platform**, click **Next**

### 4.2 Configure SAML Settings

In the SAML Settings step:

| Field | Value |
|-------|-------|
| Single sign-on URL | `http://<PLATFORM_URL>:9999/sso/saml/acs` |
| Use this for Recipient URL and Destination URL | Checked |
| Audience URI (SP Entity ID) | `http://<PLATFORM_URL>:9999/sso/saml/metadata` |
| Default RelayState | *(leave empty)* |
| Name ID format | `EmailAddress` |
| Application username | `Email` |

### 4.3 Configure Attribute Statements

Add the following attribute statements:

| Name | Name format | Value |
|------|-------------|-------|
| `email` | Basic | `user.email` |
| `firstName` | Basic | `user.firstName` |
| `lastName` | Basic | `user.lastName` |

### 4.4 Configure Group Attribute Statement

In the **Group Attribute Statements** section:

| Name | Name format | Filter | Value |
|------|-------------|--------|-------|
| `groups` | Basic | Matches regex | `.*` |

This sends all of the user's Okta groups. To limit which groups are sent, adjust the regex filter. For example:
- `Catalyst.*` — only groups starting with "Catalyst"
- `Engineering|Analytics|DataScience` — specific groups only

### 4.5 Complete Setup

1. Click **Next**, then select **I'm an Okta customer adding an internal app**
2. Click **Finish**

### 4.6 Assign Users and Groups

1. Go to the **Assignments** tab
2. Click **Assign** > **Assign to Groups**
3. Select the Okta groups that should have access to Catalyst

### 4.7 Get IdP Metadata

1. Go to the **Sign On** tab
2. Under **SAML Signing Certificates**, find the active certificate
3. Click **Actions** > **View IdP metadata**
4. Copy the metadata URL from the browser address bar
   - Example: `https://yourcompany.okta.com/app/<app-id>/sso/saml/metadata`

### 4.8 Register in Catalyst

```bash
curl -X POST http://192.168.1.18:8000/auth/sso/providers \
  -H "Authorization: Bearer <admin-token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Okta SSO",
    "domain": "yourcompany.com",
    "metadata_url": "https://yourcompany.okta.com/app/<app-id>/sso/saml/metadata",
    "group_claim_attribute": "groups"
  }'
```

---

## 5. IdP Setup: Google Workspace

### 5.1 Create Custom SAML App

1. Sign in to the [Google Admin Console](https://admin.google.com)
2. Navigate to **Apps** > **Web and mobile apps** > **Add app** > **Add custom SAML app**
3. Enter app name: **Catalyst Data Platform**, click **Continue**

### 5.2 Download Google IdP Metadata

1. On the **Google Identity Provider details** page, click **Download Metadata**
2. Save the XML file — you will upload this to Catalyst
3. Click **Continue**

### 5.3 Configure Service Provider Details

| Field | Value |
|-------|-------|
| ACS URL | `http://<PLATFORM_URL>:9999/sso/saml/acs` |
| Entity ID | `http://<PLATFORM_URL>:9999/sso/saml/metadata` |
| Start URL | `http://<PLATFORM_URL>:3000/login` |
| Name ID format | `EMAIL` |
| Name ID | `Basic Information > Primary email` |

Click **Continue**.

### 5.4 Configure Attribute Mapping

| Google Directory Attribute | App Attribute |
|----------------------------|---------------|
| Primary email | `email` |
| First name | `firstName` |
| Last name | `lastName` |

### 5.5 Configure Group Membership (Optional)

Google Workspace does not natively include group membership in SAML assertions by default. To include groups:

1. In the SAML app settings, under **Attribute mapping**, click **Add mapping**
2. Select **Group membership** as the source
3. Set the app attribute name to `groups`
4. Select which Google Groups to include

Alternatively, groups can be managed manually in Catalyst using the group mapping configuration.

### 5.6 Enable the App

1. Go to **User access** for the app
2. Set the service status to **ON for everyone** (or select specific organizational units)
3. Click **Save**

### 5.7 Register in Catalyst

Since Google provides metadata as a downloaded file (not a URL), use `metadata_xml`:

```bash
# Read the downloaded metadata file
METADATA_XML=$(cat google-metadata.xml)

curl -X POST http://192.168.1.18:8000/auth/sso/providers \
  -H "Authorization: Bearer <admin-token>" \
  -H "Content-Type: application/json" \
  -d "{
    \"name\": \"Google Workspace SSO\",
    \"domain\": \"yourcompany.com\",
    \"metadata_xml\": $(jq -Rs . < google-metadata.xml),
    \"group_claim_attribute\": \"groups\"
  }"
```

Or use the Catalyst UI: Configurations > SSO > Add Provider > Upload XML.

---

## 6. IdP Setup: Generic SAML 2.0

For any SAML 2.0 compliant identity provider not listed above:

### 6.1 Information Needed from Your IdP

| Item | Description |
|------|-------------|
| **IdP Metadata XML or URL** | The IdP's SAML metadata document |
| **IdP Entity ID** | Unique identifier for the IdP |
| **IdP SSO URL** | The endpoint where SAML AuthnRequests are sent |
| **IdP Certificate** | X.509 certificate for validating SAML signatures |

### 6.2 Information to Provide to Your IdP

| Item | Catalyst Value |
|------|----------------|
| **SP Entity ID** | `http://<PLATFORM_URL>:9999/sso/saml/metadata` |
| **ACS URL** | `http://<PLATFORM_URL>:9999/sso/saml/acs` |
| **ACS Binding** | HTTP-POST |
| **NameID Format** | Email Address |
| **Required Attributes** | `email` (email address of the user) |
| **Optional Attributes** | `firstName`, `lastName`, `groups` |

### 6.3 Attribute Requirements

The IdP must send at minimum:
- **NameID** as email address, OR
- An attribute containing the user's email address

For group-based access:
- An attribute containing a list of group names (configurable name, default: `groups`)

### 6.4 Register in Catalyst

Provide either the metadata URL or the metadata XML when creating the provider.

---

## 7. Group Claim Mapping

After registering an SSO provider, configure group mappings to connect IdP groups to Catalyst GBAC groups.

### 7.1 How It Works

When a user logs in via SSO:
1. The SAML assertion includes a group claim attribute (e.g., `groups: ["Engineering", "Analytics"]`)
2. Catalyst looks up each IdP group name in the `sso_group_mappings` table
3. The user is added to (or removed from) the corresponding Catalyst groups
4. The user inherits permissions through GBAC group membership

### 7.2 Create Mappings via UI

1. Navigate to **Configurations** > **SSO** tab
2. Click on the SSO provider to expand it
3. In the **Group Mappings** panel, click **Add Mapping**
4. Select the IdP group name (type it manually) and the target Catalyst group
5. Click **Save**

### 7.3 Create Mappings via API

```bash
# List existing Catalyst groups to find their IDs
curl http://192.168.1.18:8000/groups \
  -H "Authorization: Bearer <admin-token>"

# Create a mapping
curl -X POST http://192.168.1.18:8000/auth/sso/providers/<provider-id>/mappings \
  -H "Authorization: Bearer <admin-token>" \
  -H "Content-Type: application/json" \
  -d '{
    "idp_group_name": "Engineering",
    "catalyst_group_id": "<data-engineers-group-uuid>"
  }'
```

### 7.4 Example Mapping Configuration

| IdP Group Name | Catalyst Group | Effect |
|----------------|---------------|--------|
| `Engineering` | Data Engineers | Members get Data Engineer role permissions |
| `Analytics` | Business Analysts | Members get Business Analyst role permissions |
| `DevOps` | Platform Administrators | Members get admin access (via super_admin) |
| `Compliance` | Log Auditors | Members get Viewer + logs:reader override |
| `Data Science` | Data Scientists | Members get Data Scientist role permissions |

### 7.5 Auto-Create Groups

If a provider has `auto_create_groups` enabled:
- When an unmapped IdP group name appears in a SAML assertion, Catalyst automatically creates a new group named `<IdP Group Name> (SSO)`
- The new group is marked as `is_idp_managed = true`
- A mapping is created automatically
- The new group has no role or permissions by default — an admin must assign a role afterwards

### 7.6 Group Sync Behavior

| Scenario | Behavior |
|----------|----------|
| User gains a group in IdP | Added to mapped Catalyst group on next SSO login |
| User loses a group in IdP | Removed from mapped Catalyst group on next SSO login |
| IdP group has no mapping | Ignored (unless `auto_create_groups` is enabled) |
| User is in non-IdP groups | Not affected — only IdP-managed group memberships are synced |
| User logs in with password | No group sync occurs (only on SSO login) |

---

## 8. Testing

### 8.1 Test SSO Connection

Before users attempt to log in, test the connection:

**Via UI:**
1. Go to Configurations > SSO > click the provider
2. Click **Test Connection**
3. Verify the test shows:
   - Success status
   - Correct IdP Entity ID
   - Valid certificate expiration date
   - Expected attributes listed

**Via API:**
```bash
curl -X POST http://192.168.1.18:8000/auth/sso/providers/<provider-id>/test \
  -H "Authorization: Bearer <admin-token>"
```

Expected response:
```json
{
  "success": true,
  "entity_id": "https://idp.example.com/...",
  "sso_url": "https://idp.example.com/saml/sso",
  "certificate_expires_at": "2027-06-15T00:00:00Z",
  "attributes": ["email", "firstName", "lastName", "groups"]
}
```

### 8.2 Test Login Flow

1. Open an incognito/private browser window
2. Navigate to `http://<PLATFORM_URL>:3000/login`
3. Enter an email address on the SSO domain (e.g., `testuser@yourcompany.com`)
4. Verify the "Sign in with SSO" button appears
5. Click the button
6. Verify you are redirected to the IdP login page
7. Authenticate at the IdP
8. Verify you are redirected back to Catalyst and logged in

### 8.3 Verify Group Sync

After a successful SSO login:

1. Go to **User Management** and find the SSO user
2. Verify the user's groups match the expected IdP group mappings
3. Check the **Auth Audit Log** for an `sso_group_sync` event
4. Verify the user's effective permissions are correct

**Via API:**
```bash
# Check the user's groups and permissions
curl http://192.168.1.18:8000/auth/me \
  -H "Authorization: Bearer <user-token>"
```

### 8.4 Test IdP-Initiated Login

1. Sign in to your IdP portal (e.g., Okta dashboard, Azure MyApps)
2. Click the Catalyst application tile
3. Verify you are redirected to Catalyst and logged in

---

## 9. Troubleshooting

### 9.1 "No SSO provider found for domain"

**Cause:** The email domain does not match any active SSO provider.

**Resolution:**
1. Verify the provider is configured: `GET /auth/sso/providers`
2. Check the domain matches exactly (case-insensitive)
3. Ensure `is_active` is `true`
4. Ensure the `sso_enabled` feature flag is `true`

### 9.2 "SAML Response signature validation failed"

**Cause:** Certificate mismatch between IdP and GoTrue.

**Resolution:**
1. Re-download the IdP metadata and update the provider
2. If using `metadata_url`, update the provider to refresh the certificate
3. Verify the IdP certificate has not been rotated without updating Catalyst
4. Check that the IdP signing certificate is in the metadata XML

### 9.3 "Invalid ACS URL" or "Destination mismatch"

**Cause:** The ACS URL configured in the IdP does not match GoTrue's ACS endpoint.

**Resolution:**
1. Verify the ACS URL in the IdP matches exactly: `http://<PLATFORM_URL>:9999/sso/saml/acs`
2. Check for trailing slashes — they must match
3. Ensure the protocol (http/https) matches
4. If using a reverse proxy, ensure it forwards to the correct port

### 9.4 "Audience restriction validation failed"

**Cause:** The SP Entity ID in the IdP does not match GoTrue's Entity ID.

**Resolution:**
1. Verify the Entity ID in the IdP matches: `http://<PLATFORM_URL>:9999/sso/saml/metadata`
2. Download the SP metadata from `GET /auth/sso/metadata` and compare

### 9.5 CORS Errors on SSO Redirect

**Cause:** The UI is trying to call GoTrue directly instead of through the Python API proxy.

**Resolution:**
- SSO initiation should go through `POST /auth/sso/initiate` on the Python API (port 8000), not directly to GoTrue (port 9999)
- Verify the UI is using the correct API URL (`NEXT_PUBLIC_API_URL`)

### 9.6 Group Claims Missing from Assertion

**Cause:** The IdP is not configured to send group membership in the SAML assertion.

**Resolution:**

**For Microsoft Entra ID:**
1. Check that a group claim is configured (see section 3.4)
2. Verify the groups are assigned to the application
3. If using group Object IDs, switch to display names

**For Okta:**
1. Verify the group attribute statement is configured (see section 4.4)
2. Check that the regex filter matches the desired groups
3. Verify the groups are assigned to the application

**For Google Workspace:**
1. Verify group membership attribute mapping is configured (see section 5.5)
2. Note that Google Workspace has limited group claim support

### 9.7 User Created but No Groups Assigned

**Cause:** Group mappings are not configured, or the IdP group names do not match.

**Resolution:**
1. Check `GET /auth/sso/providers/<id>/mappings` for existing mappings
2. Verify the IdP group names match exactly (case-sensitive)
3. Check the `group_claim_attribute` matches what the IdP sends
4. Review the audit log for `sso_group_sync` events to see what group names were received
5. Enable `auto_create_groups` temporarily to discover what group names the IdP sends

### 9.8 Certificate Expiration Warnings

**Cause:** The IdP signing certificate is approaching expiration.

**Resolution:**
1. Run a connection test to check the certificate expiration date
2. Coordinate with your IdP administrator to rotate the certificate
3. After the IdP certificate is updated:
   - If using `metadata_url`: Update the provider to refresh (the metadata URL usually serves the new certificate)
   - If using `metadata_xml`: Upload the new metadata XML

### 9.9 SSO Login Works but Permissions Are Wrong

**Cause:** Group mappings point to the wrong Catalyst groups, or groups have incorrect roles.

**Resolution:**
1. Verify group mappings: `GET /auth/sso/providers/<id>/mappings`
2. Check that target Catalyst groups have the correct role assigned
3. Review the user's effective permissions: `GET /auth/me`
4. Check the audit log for the most recent `sso_group_sync` event to see which groups were applied
