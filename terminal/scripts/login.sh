#!/usr/bin/env bash
set -euo pipefail

# login.sh — Authenticate with the Catalyst API and store JWT token.
#
# Usage:
#   login.sh                       # interactive (prompts for email/password)
#   login.sh email password        # non-interactive
#   login.sh --test                # use test account
#   login.sh --status              # show current auth state
#   login.sh --clear               # remove stored token

# shellcheck disable=SC1091
source "$(dirname "$0")/_common.sh"

TOKEN_FILE="$HOME/.catalyst_token"

usage() {
    echo "Usage: login.sh [OPTIONS] [email] [password]"
    echo ""
    echo "Authenticate with the Catalyst API and store JWT token."
    echo ""
    echo "Options:"
    echo "  --test      Use the AI test account"
    echo "  --status    Show current authentication state"
    echo "  --clear     Remove stored token"
    echo "  --help      Show this help message"
    echo ""
    echo "Examples:"
    echo "  login.sh                           # interactive login"
    echo "  login.sh admin@example.com pass    # non-interactive"
    echo "  login.sh --test                    # test account"
}

do_clear() {
    if [ -f "$TOKEN_FILE" ]; then
        rm -f "$TOKEN_FILE"
        unset CATALYST_TOKEN 2>/dev/null || true
        echo -e "${GREEN}Token cleared.${NC}"
    else
        echo -e "${YELLOW}No token file found.${NC}"
    fi
}

do_status() {
    if [ -z "${CATALYST_TOKEN:-}" ]; then
        if [ -f "$TOKEN_FILE" ]; then
            # shellcheck disable=SC1090
            source "$TOKEN_FILE"
        fi
    fi

    if [ -z "${CATALYST_TOKEN:-}" ]; then
        echo -e "${YELLOW}Not authenticated.${NC} Run: login.sh"
        return 1
    fi

    local response status_code body
    response=$(curl -s -w "\n%{http_code}" \
        "$API_URL/auth/user" \
        -H "Authorization: Bearer $CATALYST_TOKEN" 2>/dev/null) || {
        echo -e "${RED}Failed to connect to API at $API_URL${NC}"
        return 1
    }

    body=$(echo "$response" | head -n -1)
    status_code=$(echo "$response" | tail -n 1)

    if [ "$status_code" = "200" ]; then
        local email
        email=$(echo "$body" | jq -r '.email // .user.email // "unknown"' 2>/dev/null)
        echo -e "${GREEN}Authenticated as ${CYAN}${email}${NC}"
        echo "$body" | jq '.' 2>/dev/null || echo "$body"
    else
        echo -e "${RED}Token is invalid or expired (HTTP $status_code).${NC}"
        echo -e "Run: ${CYAN}login.sh${NC} to re-authenticate."
        return 1
    fi
}

do_login() {
    local email="$1"
    local password="$2"

    local response status_code body json_payload
    json_payload=$(jq -n --arg e "$email" --arg p "$password" '{email: $e, password: $p}')
    response=$(curl -s -w "\n%{http_code}" \
        "$API_URL/auth/login" \
        -H "Content-Type: application/json" \
        -d "$json_payload" 2>/dev/null) || {
        echo -e "${RED}Failed to connect to API at $API_URL${NC}"
        return 1
    }

    body=$(echo "$response" | head -n -1)
    status_code=$(echo "$response" | tail -n 1)

    if [ "$status_code" = "200" ] || [ "$status_code" = "201" ]; then
        local token
        token=$(echo "$body" | jq -r '.access_token // empty' 2>/dev/null)

        if [ -z "$token" ]; then
            echo -e "${RED}Login succeeded but no access_token in response.${NC}"
            echo "$body" | jq '.' 2>/dev/null || echo "$body"
            return 1
        fi

        # Validate JWT format (three base64url segments separated by dots)
        if ! [[ "$token" =~ ^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$ ]]; then
            echo -e "${RED}Invalid token format received from API.${NC}" >&2
            return 1
        fi

        # Store token securely (single quotes prevent expansion when sourced)
        printf "export CATALYST_TOKEN='%s'\n" "$token" > "$TOKEN_FILE"
        chmod 600 "$TOKEN_FILE"

        # Export for current shell
        export CATALYST_TOKEN="$token"

        echo -e "${GREEN}Authenticated as ${CYAN}${email}${NC}"
        echo -e "Token stored in ${TOKEN_FILE}"
    else
        echo -e "${RED}Login failed (HTTP $status_code).${NC}"
        echo "$body" | jq '.detail // .error // .message // .' 2>/dev/null || echo "$body"
        return 1
    fi
}

# Parse arguments
case "${1:-}" in
    --help|-h)
        usage
        exit 0
        ;;
    --clear)
        do_clear
        exit 0
        ;;
    --status)
        do_status
        exit $?
        ;;
    --test)
        if [ -z "${CATALYST_TEST_PASSWORD:-}" ]; then
            echo -e "${RED}Set CATALYST_TEST_PASSWORD to use --test.${NC}" >&2
            exit 1
        fi
        echo -e "${CYAN}Logging in with test account...${NC}"
        do_login "claude@splittingatom.com" "$CATALYST_TEST_PASSWORD"
        exit $?
        ;;
    "")
        # Interactive mode
        read -rp "Email: " email
        read -rsp "Password: " password
        echo ""
        do_login "$email" "$password"
        exit $?
        ;;
    *)
        # Non-interactive: login.sh email password
        if [ -z "${2:-}" ]; then
            echo -e "${RED}Usage: login.sh email password${NC}"
            exit 1
        fi
        do_login "$1" "$2"
        exit $?
        ;;
esac
