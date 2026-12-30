#!/usr/bin/env python3
"""Create sample test users for each GBAC group in Catalyst.

Each user gets:
- Email: t-<slug>@splittingatom.com
- Password: $TEST_USERS_PASSWORD
- Membership in their respective group

Users are created in both:
1. Supabase GoTrue (for authentication)
2. Catalyst app DB (for GBAC permissions)
"""

import os
import sys
import time

import httpx

# Load .env from project root
env_path = os.path.join(os.path.dirname(__file__), "..", ".env")
if os.path.exists(env_path):
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())

GOTRUE_URL = os.getenv("SUPABASE_URL", "http://192.168.1.18:9999")
SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "")
ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "")
API_URL = "http://192.168.1.18:8000"
PASSWORD = os.getenv("TEST_USERS_PASSWORD", "")
ADMIN_PASSWORD = os.getenv("CATALYST_ADMIN_PASSWORD", "")
if not PASSWORD or not ADMIN_PASSWORD:
    sys.exit("Set TEST_USERS_PASSWORD and CATALYST_ADMIN_PASSWORD")

# Group definitions from 05-gbac-seed-groups.sql
TEST_USERS = [
    {
        "email": "t-admin@splittingatom.com",
        "display_name": "Test Admin",
        "group_id": "b0000001-0000-0000-0000-000000000001",
        "group_name": "Platform Administrators",
        "is_super_admin": True,
    },
    {
        "email": "t-engineer@splittingatom.com",
        "display_name": "Test Data Engineer",
        "group_id": "b0000001-0000-0000-0000-000000000002",
        "group_name": "Data Engineers",
    },
    {
        "email": "t-analyst@splittingatom.com",
        "display_name": "Test Business Analyst",
        "group_id": "b0000001-0000-0000-0000-000000000003",
        "group_name": "Business Analysts",
    },
    {
        "email": "t-scientist@splittingatom.com",
        "display_name": "Test Data Scientist",
        "group_id": "b0000001-0000-0000-0000-000000000004",
        "group_name": "Data Scientists",
    },
    {
        "email": "t-viewer@splittingatom.com",
        "display_name": "Test Viewer",
        "group_id": "b0000001-0000-0000-0000-000000000005",
        "group_name": "Viewers",
    },
    {
        "email": "t-scheduler@splittingatom.com",
        "display_name": "Test Scheduler Operator",
        "group_id": "b0000001-0000-0000-0000-000000000010",
        "group_name": "Scheduler Operators",
    },
    {
        "email": "t-auditor@splittingatom.com",
        "display_name": "Test Log Auditor",
        "group_id": "b0000001-0000-0000-0000-000000000011",
        "group_name": "Log Auditors",
    },
    {
        "email": "t-config@splittingatom.com",
        "display_name": "Test Config Manager",
        "group_id": "b0000001-0000-0000-0000-000000000012",
        "group_name": "Config Managers",
    },
    {
        "email": "t-ingestion@splittingatom.com",
        "display_name": "Test Ingestion Operator",
        "group_id": "b0000001-0000-0000-0000-000000000013",
        "group_name": "Ingestion Operators",
    },
    {
        "email": "t-queryuser@splittingatom.com",
        "display_name": "Test Query Power User",
        "group_id": "b0000001-0000-0000-0000-000000000014",
        "group_name": "Query Power Users",
    },
]


def create_gotrue_user(client: httpx.Client, email: str, password: str) -> dict | None:
    """Create a user in Supabase GoTrue via admin API."""
    resp = client.post(
        f"{GOTRUE_URL}/admin/users",
        headers={
            "Authorization": f"Bearer {SERVICE_KEY}",
            "apikey": SERVICE_KEY,
            "Content-Type": "application/json",
        },
        json={
            "email": email,
            "password": password,
            "email_confirm": True,
        },
        timeout=10.0,
    )
    if resp.status_code in (200, 201):
        return resp.json()
    elif resp.status_code == 422 and "already been registered" in resp.text:
        print(f"  GoTrue: already exists, skipping")
        return {"id": None, "already_exists": True}
    else:
        print(f"  GoTrue error {resp.status_code}: {resp.text}")
        return None


def get_admin_token(client: httpx.Client) -> str | None:
    """Log in as admin to get a JWT for API calls."""
    resp = client.post(
        f"{API_URL}/auth/login",
        json={
            "email": "admin@splittingatom.com",
            "password": ADMIN_PASSWORD,
        },
        timeout=10.0,
    )
    if resp.status_code == 200:
        return resp.json().get("access_token")
    print(f"Admin login failed {resp.status_code}: {resp.text}")
    return None


def create_app_user(
    client: httpx.Client,
    token: str,
    email: str,
    display_name: str,
    group_id: str,
    is_super_admin: bool = False,
) -> dict | None:
    """Create a user in the Catalyst app DB via API."""
    resp = client.post(
        f"{API_URL}/users",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json={
            "email": email,
            "display_name": display_name,
            "group_ids": [group_id],
            "is_super_admin": is_super_admin,
        },
        timeout=10.0,
    )
    if resp.status_code == 200:
        return resp.json()
    elif resp.status_code == 400 and "already exists" in resp.text:
        print(f"  App DB: already exists, skipping")
        return {"already_exists": True}
    else:
        print(f"  App DB error {resp.status_code}: {resp.text}")
        return None


def main():
    if not SERVICE_KEY:
        print("ERROR: SUPABASE_SERVICE_KEY not set in .env")
        sys.exit(1)

    print("=" * 60)
    print("Creating test users for each GBAC group")
    print("=" * 60)
    print(f"GoTrue URL: {GOTRUE_URL}")
    print(f"API URL:    {API_URL}")
    print(f"Password:   {PASSWORD} (same for all)")
    print()

    with httpx.Client() as client:
        # Step 1: Get admin JWT
        print("Logging in as admin...")
        token = get_admin_token(client)
        if not token:
            print("Failed to get admin token. Is auth enabled and the API running?")
            sys.exit(1)
        print("Admin token acquired.\n")

        created = 0
        skipped = 0
        failed = 0

        for user_def in TEST_USERS:
            email = user_def["email"]
            display_name = user_def["display_name"]
            group_id = user_def["group_id"]
            group_name = user_def["group_name"]
            is_super_admin = user_def.get("is_super_admin", False)

            print(f"--- {display_name} ({email}) ---")
            print(f"  Group: {group_name}")

            # Create in GoTrue
            gotrue_result = create_gotrue_user(client, email, PASSWORD)
            if gotrue_result is None:
                failed += 1
                print()
                continue

            if gotrue_result.get("already_exists"):
                # User exists in GoTrue, try app DB anyway
                pass
            else:
                supabase_id = gotrue_result.get("id")
                print(f"  GoTrue: created (ID: {supabase_id})")

            # Create in app DB
            app_result = create_app_user(
                client, token, email, display_name, group_id, is_super_admin
            )
            if app_result is None:
                failed += 1
            elif app_result.get("already_exists"):
                skipped += 1
            else:
                user_id = app_result.get("id", "unknown")
                perms = app_result.get("effective_permissions", {})
                print(f"  App DB: created (ID: {user_id})")
                if is_super_admin:
                    print(f"  Super Admin: Yes")
                created += 1

            # Small delay to avoid rate limiting
            time.sleep(0.2)
            print()

        print("=" * 60)
        print(f"Results: {created} created, {skipped} skipped, {failed} failed")
        print("=" * 60)
        print()
        print("All test users use the password in TEST_USERS_PASSWORD")
        print("Email prefix 't-' indicates test accounts.")


if __name__ == "__main__":
    main()
