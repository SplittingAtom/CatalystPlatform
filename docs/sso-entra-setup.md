# Setting up single sign-on with Microsoft Entra ID

Catalyst and Catalyst Foundry can sign people in with Microsoft Entra ID (formerly Azure AD) over
OpenID Connect. Design and decisions: [specs/entra-sso-oidc.md](specs/entra-sso-oidc.md).

**What you get**

- A **Sign in with Microsoft** button on the Catalyst login page. Foundry sends people to that same page and gets
  them back afterwards.
- Access comes from **Entra app roles** mapped to Catalyst GBAC groups. A person with no mapped role gets no
  account.
- Password sign-in keeps working beside SSO. The setup super admin always keeps its password and is the way back
  in when Entra is unavailable.
- Catalyst stores no Entra tokens.

**What it does not do (yet)**

- No SCIM provisioning (Phase 2). Changes to someone's access take effect at their next sign-in, and their
  session ends within 12 hours.
- No SAML.
- No single sign-out.
- Mappings can never make someone a super admin.

---

## 1. Register the app in Entra

Do this in the Entra admin centre (`entra.microsoft.com`) as an Application Administrator.

1. **Identity → Applications → App registrations → New registration**
   - Name: `Catalyst` (one registration per app; never share Kobe's or another app's registration).
   - Supported account types: **Accounts in this organizational directory only** (single tenant).
   - Redirect URI: platform **Web**, value
     `https://catalyst-api.atom.splittingatom.io/auth/sso/callback/<slug>`. The `<slug>` is the provider slug
     you will use in Catalyst; `entra` is a good choice. Catalyst's provider form shows this exact URI.
2. From **Overview**, copy the **Directory (tenant) ID** and **Application (client) ID**.
3. **Certificates & secrets → Client secrets → New client secret.** Copy the secret **value** (not its ID). Note
   when it expires and put the renewal in a calendar.
4. **Token configuration → Add optional claim → ID token**, and add:
   - `email`
   - `upn`
   - `xms_edov` (email domain owner verified)
   - `acrs`, only if you plan to require MFA (see *Optional: require MFA*)

   Accept the prompt to add the Microsoft Graph `email` / `profile` permissions.

   Don't skip `xms_edov`. Without it, an admin-expected link (section 3) never applies. An existing Catalyst
   account with no password can then never be linked, and the sign-in is refused with `link_unavailable`.
5. **App roles → Create app role** (allowed member types: Users/Groups) for each role you will map. These match
   the mappings Catalyst seeds:

   | Display name | Value | Seeded mapping in Catalyst |
   | --- | --- | --- |
   | Catalyst Data Engineer | `Catalyst.DataEngineer` | Data Engineers |
   | Catalyst Business Analyst | `Catalyst.BusinessAnalyst` | Business Analysts |
   | Catalyst Data Scientist | `Catalyst.DataScientist` | Data Scientists |
   | Catalyst Viewer | `Catalyst.Viewer` | Viewers |

6. **Enterprise applications → Catalyst:**
   - **Properties → Assignment required? = Yes.** Only assigned people can sign in.
   - **Users and groups → Add user/group:** assign Entra groups to the app roles above. Prefer groups over
     individual users.
     - Always pick a role. An assignment that shows **Default Access** sends no role, and the sign-in is refused.
     - Assigning a *group* needs Entra ID P1. On the free tier, assign users directly.

### Optional: require MFA (needs Entra ID P1)

Catalyst trusts Entra's MFA. It does not have a second factor of its own.

1. **Protection → Conditional Access → Authentication contexts → New:** ID `c1`, name "Catalyst MFA", tick
   *Publish to apps*.
2. **Conditional Access → New policy:**
   - Target resources: *Authentication context* `c1`, plus the Catalyst app.
   - Grant: *Require multifactor authentication*.
   - Use one policy for every in-house app that shares the tenant.
3. Add the `acrs` optional claim (step 4 above).
4. In Catalyst, turn on **Require MFA** for the provider. Sign-ins that don't prove MFA are then refused.

Require MFA is **off by default** until this has been verified on a real P1 tenant.

## 2. Configure Catalyst

### Option A: Settings page (super admin)

1. Go to **User Management → Single sign-on → Add provider**.
2. Fill in:
   - **Slug:** must match the redirect URI, e.g. `entra`.
   - **Display name:** shown on the button, e.g. `Microsoft`.
   - **Tenant ID, Client ID, Client secret:** from section 1.
   - **Allowed email domains:** your tenant's verified domains, e.g. `splittingatom.com`. Only addresses in these
     domains count as verified. That matters for creating accounts and linking existing ones.
3. **Save.** Catalyst checks the tenant's discovery document and refuses a wrong tenant or a multi-tenant
   authority (`common`, `organizations`, `consumers`).
4. Use **Test connection** at any time to repeat the check.
5. Review **Access mappings.** The four mappings above are seeded on the first provider. Add or remove mappings
   as needed.

You can't map:
- **Platform Administrators**
- any group whose role grants **contributor** or **admin** on *User management*

Super admin is always granted by hand.

The API needs `SSO_ENCRYPTION_KEY` (a Fernet key) to store a client secret entered on this page:

```bash
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
sudo kubectl -n catalyst create secret generic catalyst-sso-key --from-literal=SSO_ENCRYPTION_KEY=<key>
# then reference it from the api Deployment env (secretKeyRef catalyst-sso-key / SSO_ENCRYPTION_KEY)
```

Rotating `SSO_ENCRYPTION_KEY` makes stored client secrets unreadable: enter the secret again afterwards.

### Option B: Kubernetes Secret (configuration as code)

```bash
sudo kubectl -n catalyst create secret generic catalyst-sso-entra \
  --from-literal=SSO_ENTRA_TENANT_ID=<tenant-guid> \
  --from-literal=SSO_ENTRA_CLIENT_ID=<client-id> \
  --from-literal=SSO_ENTRA_CLIENT_SECRET=<secret-value> \
  --from-literal=SSO_ENTRA_DISPLAY_NAME=Microsoft
```

Then on the `api` Deployment:
- add `envFrom: [{secretRef: {name: catalyst-sso-entra}}]`
- set `SSO_PROVIDERS_FROM_SECRET=entra`

The provider is created at API start-up and shown read-only. Only its enabled switch and its mappings can be
changed on the page. The secret never enters the database.

### Environment reference (api Deployment)

| Variable | Default | Meaning |
| --- | --- | --- |
| `SSO_ENABLED` | `true` | `false` is the kill switch: the button disappears, SSO routes return 404, and every SSO session ends. Password sessions are untouched. |
| `SSO_ENCRYPTION_KEY` | — | Fernet key. Seals client secrets entered on the Settings page and the sign-in state cookie. |
| `SSO_PROVIDERS_FROM_SECRET` | — | Comma list of slugs read from `SSO_<SLUG>_*` env vars. |
| `SSO_UI_BASE_URL` | `https://catalyst.atom.splittingatom.io` | Where the callback sends the browser. |
| `SSO_PUBLIC_API_URL` | `https://catalyst-api.atom.splittingatom.io` | Base of the redirect URI. |
| `SSO_RETURN_HOSTS` | `catalyst.atom…,foundry.atom…` | Hosts a sign-in may return to. |
| `SSO_ENTRA_AUTHORITY` | `https://login.microsoftonline.com` | Override **only** for the in-cluster mock IdP in tests. A warning is logged when it is set. |

**Network.** The API pods call `login.microsoftonline.com` on 443 for discovery, signing keys and the token
endpoint. The `catalyst` NetworkPolicies are ingress-only today, so nothing needs to change. If egress is ever restricted, allow the api pods 443 to the internet (Entra's IP ranges are not stable).

## 3. Existing Catalyst users

Catalyst never links an Entra sign-in to an existing account by email alone, because Entra's `email` claim can be
edited by the user. There are two ways to link:

- **The user proves it.** On their first Microsoft sign-in, Catalyst says an account with that address exists. The
  user then signs in with their Catalyst password once, and the two are linked.
- **An admin expects it.** Go to **User Management → Users → user → Expect SSO link** and choose a provider. The
  next Microsoft sign-in from that user links automatically if the ID token meets all of these:
  - its address is in an allowed domain
  - the address is verified
  - it carries `xms_edov: true`, which needs the optional claim from step 4

  The expectation is single use and expires after 14 days. If the token falls short, the expectation is left in
  place and the audit log lists what was missing (`expected_link_missing`).

People created through Microsoft sign-in are **SSO only**: they have no Catalyst password and can't set or
recover one. The setup super admin can never be linked to Entra. It stays a local break-glass account.

## 4. Sessions

- An SSO session lasts at most **12 hours** by default (per-provider *Max session hours*). After that, the person
  signs in through Microsoft again, usually without a prompt.
- Deactivating a user in Catalyst ends their sessions in Catalyst and Foundry at once.
- Disabling or deleting a provider, or unlinking an identity, ends that provider's sessions.
- Disabling someone in Entra stops new sign-ins at once, and their current session ends within the session limit.
  SCIM (Phase 2) will make it immediate.

## 5. Troubleshooting (`/login?sso_error=…`)

| Code | Meaning | Fix |
| --- | --- | --- |
| `not_allowed` | No mapped app role, an unverified address, or another refusal. | Read the `login_failure` audit row (below). Usually: assign the user (or their group) an app role. |
| `link_unavailable` | A Catalyst account with this address exists, has no password, and the token can't use an expected link. | Add the `xms_edov` optional claim (step 4) and set **Expect SSO link** on the user (section 3). |
| `mfa_missing` | Require MFA is on and the sign-in did not prove MFA. | Apply the Conditional Access policy for auth context `c1` to the user. |
| `groups_overage` | The provider uses group claims and the user is in too many groups. | Switch the provider to app roles (recommended), or emit only "Groups assigned to the application". |
| `tenant_mismatch` | The token came from another tenant. | Check the tenant ID; use a single-tenant registration. |
| `token_invalid` / `state_invalid` | The sign-in expired, was replayed, or was tampered with. | Start again from the login page. If it persists, check the API pod's clock and the client secret. |
| `deactivated` | The Catalyst account is deactivated. | Reactivate it under User Management → Users. |
| `provider_unavailable` | Catalyst could not reach Entra. | Check egress from the api pods to `login.microsoftonline.com`. Password sign-in still works. |
| `sso_disabled` | `SSO_ENABLED=false`. | Expected during an incident; re-enable when ready. |

### Reading the audit row

Every refused sign-in writes a `login_failure` row to `public.auth_audit_log`. Its `details` hold:
- `reason`: the coarse audit reason.
- `detail`: the precise cause (table below).
- `diagnostics`: what the ID token carried:
  - `email`, and `email_source` (`email`, `upn`, `preferred_username` or `none`)
  - `email_domain_allowed`, `email_verified`, `xms_edov`
  - `expected_link_missing`
  - `access_claim`, and `access_values` (the roles or groups received, up to 20)

Diagnostics are never shown in the browser.

```sql
SELECT created_at, details->>'reason', details->>'detail', details->'diagnostics'
FROM public.auth_audit_log
WHERE event_type = 'login_failure' AND details->>'method' = 'sso'
ORDER BY created_at DESC LIMIT 10;
```

| `detail` | Meaning |
| --- | --- |
| `no_mapped_value` | None of `access_values` matches a mapping. Check the app-role assignment (not *Default Access*) and the role values. |
| `mapped_groups_above_ceiling` | The only mapped groups are ones a mapping can't grant (section 2). |
| `address_unverified` | The address isn't in an allowed domain, came from `preferred_username` (add the `upn` claim), or is a guest. |
| `jit_disabled` | New accounts are off for this provider. |
| `no_group_access` | Signed in as a linked user, but after mapping they have no group or role. |
| `expected_link_not_eligible` | An existing passwordless account; the token misses something listed in `expected_link_missing`, usually `xms_edov`. |
| `no_expected_link` | The token would qualify, but no admin set **Expect SSO link** on the user. |
| `account_inactive` | The matching Catalyst account is deactivated. |
| `setup_super_admin_is_local_only` | The break-glass admin can't be linked. |

## Shared tenant with other apps

When Kobe, Catalyst and Foundry share one Entra tenant, follow the conventions in Kobe's spec §14a:
- one app registration per app
- identity keyed on `oid` + `tid`, never email
- issuer pinned to the tenant
- one Conditional Access MFA policy for all the apps
- app roles named `<App>.<Role>` and assigned to groups
- each app's cookies scoped to its own host
- a local break-glass admin in each app
