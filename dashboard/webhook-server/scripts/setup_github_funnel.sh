#!/bin/bash
set -e

# Setup GitHub webhook funnel: TLS termination and routing via Tailscale.
# This script configures `tailscale funnel` to expose /github-webhook publicly,
# generates or reads the shared secret, and prints setup instructions for GitHub.
# See dashboard/webhook-server/github_webhook.js and ADR 0075.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOME_DIR="${HOME:?HOME not set}"
SECRET_FILE="${HOME_DIR}/.claude/.github-webhook-secret"
WEBHOOK_PORT=7878
FUNNEL_PORT=443

# Ensure ~/.claude exists
mkdir -p "${HOME_DIR}/.claude"

# 1. Get the Tailscale DNS name, stripping the trailing dot.
echo "Getting Tailscale DNS name..."
DNS_NAME=$(tailscale status --json | jq -r '.Self.DNSName' | sed 's/\.$//')
if [ -z "$DNS_NAME" ] || [ "$DNS_NAME" = "null" ]; then
  echo "Error: Could not get Tailscale DNS name. Is Tailscale running?" >&2
  exit 1
fi
echo "Tailscale DNS name: $DNS_NAME"

# 2. Generate or read the webhook secret.
if [ -f "$SECRET_FILE" ]; then
  WEBHOOK_SECRET=$(cat "$SECRET_FILE" | tr -d '\n')
  echo "Using existing secret from $SECRET_FILE"
else
  WEBHOOK_SECRET=$(openssl rand -hex 32)
  echo "$WEBHOOK_SECRET" > "$SECRET_FILE"
  chmod 600 "$SECRET_FILE"
  echo "Generated new secret and saved to $SECRET_FILE"
fi

# 3. Set up the environment variable for the webhook server.
export GITHUB_WEBHOOK_SECRET="$WEBHOOK_SECRET"

# 4. Configure Tailscale Funnel for /github-webhook only (not /github-webhook-relay or /approve).
echo "Setting up Tailscale Funnel for /github-webhook..."
# Remove any existing funnel/serve on this port first
tailscale funnel --bg off $FUNNEL_PORT 2>/dev/null || true
tailscale serve --bg off "https+insecure://$FUNNEL_PORT" 2>/dev/null || true
# Serve only the /github-webhook path via HTTPS + Funnel (loopback not exposed).
# Funnel strips the mount path when it proxies (/github-webhook arrives as /), so the target names the path itself:
# the server matches /github-webhook exactly (#1572 review). Only that path is mounted; /github-webhook-relay, which
# also refuses loopback callers, stays private.
tailscale funnel --bg --set-path /github-webhook "http://127.0.0.1:$WEBHOOK_PORT/github-webhook"

echo ""
echo "✓ GitHub Webhook Funnel is configured"
echo ""
echo "## Your task"
echo ""
echo "1. **Enable Funnel in Tailscale Admin Console** (if not already enabled)"
echo "   https://login.tailscale.com/admin/features"
echo ""
echo "2. **Add GitHub Webhook to each board repository**"
echo "   Payload URL: https://$DNS_NAME/github-webhook"
echo "   Content type: application/json"
echo "   Secret: $WEBHOOK_SECRET"
echo "   Events (select): push, pull_request, issues, check_run, check_suite"
echo ""
echo "3. **Verify the webhook**"
echo "   After adding, GitHub will send a test ping. Check the dashboard logs:"
echo "   tail -f ~/.claude/logs/dashboard-*.log | grep github-webhook"
echo ""
echo "4. **Allowed repositories** (from your board registry):"
grep -h '"repo"' "${HOME_DIR}/.claude/.board_registry.json" 2>/dev/null | sed 's/.*"repo"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/   - \1/' || echo "   (none configured yet)"
echo ""
echo "5. **Rotate the secret**"
echo "   To rotate: regenerate $SECRET_FILE, restart webhook-server,"
echo "   re-run this script, and update each GitHub webhook with the new secret."
echo ""
