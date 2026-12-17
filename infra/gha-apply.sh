#!/usr/bin/env bash
# Plan and apply one stack from GitHub Actions, as portfolio-gha-deploy, with no access key
# and no third-party action:
#
# - GitHub's OIDC token is written to a file readable only by the runner user;
# - the pinned Terraform image assumes the role itself (AWS_ROLE_ARN plus
#   AWS_WEB_IDENTITY_TOKEN_FILE), for the S3 backend and for the provider;
# - the token is fetched again before each Terraform command, so it never expires
#   mid-run, and it is never printed.
#
#   infra/gha-apply.sh legal-chat      # needs AWS_ACCOUNT_ID and the id-token permission
set -euo pipefail

IMAGE="public.ecr.aws/hashicorp/terraform:1.17.2@sha256:6e9c1e647c31a960dc9b59e13272f9111d90010c10b717f77ffb324767660475"
REGION="us-east-2"
stack="${1:?usage: infra/gha-apply.sh <stack>}"
: "${AWS_ACCOUNT_ID:?set AWS_ACCOUNT_ID (repository secret)}"
: "${ACTIONS_ID_TOKEN_REQUEST_URL:?needs permissions: id-token: write}"
root="$(cd "$(dirname "$0")/.." && pwd)"
[ -d "$root/infra/$stack" ] || { echo "no stack at infra/$stack" >&2; exit 1; }
[ "$stack" != bootstrap ] || { echo "bootstrap is applied by a person only" >&2; exit 1; }

oidc_dir="$(mktemp -d "${RUNNER_TEMP:-/tmp}/oidc.XXXXXX")"
trap 'rm -rf "$oidc_dir"' EXIT

fetch_token() {
  local response
  response="$(curl --silent --show-error --fail \
    -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
    "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=sts.amazonaws.com")"
  (umask 077 && jq -r '.value' <<<"$response" >"$oidc_dir/token")
}

tf() {
  fetch_token
  docker run --rm \
    -u "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "$root:/repo" -w "/repo/infra/$stack" \
    -v "$oidc_dir:/oidc:ro" \
    -e AWS_ROLE_ARN="arn:aws:iam::${AWS_ACCOUNT_ID}:role/portfolio-gha-deploy" \
    -e AWS_WEB_IDENTITY_TOKEN_FILE=/oidc/token \
    -e AWS_ROLE_SESSION_NAME="gha-${GITHUB_RUN_ID:-local}" \
    -e AWS_REGION="$REGION" \
    -e TF_VAR_account_id="$AWS_ACCOUNT_ID" \
    -e TF_IN_AUTOMATION=1 -e TF_INPUT=0 \
    "$IMAGE" "$@"
}

# ECR Public limits anonymous pulls per IP, and the runners share IPs: on 2026-12-17 it
# answered "toomanyrequests: Rate exceeded" twice in one hour. Pull first, with retries.
pull_image() {
  local wait
  for wait in 5 15 30 60 0; do
    docker pull --quiet "$IMAGE" && return 0
    [ "$wait" = 0 ] || { echo "pull refused; again in ${wait}s" >&2; sleep "$wait"; }
  done
  return 1
}
pull_image

tf init -backend-config="bucket=portfolio-tfstate-${AWS_ACCOUNT_ID}-${REGION}"

# -detailed-exitcode: 0 no changes, 2 changes, 1 error.
status=0
tf plan -detailed-exitcode -lock-timeout=120s -out=ci.tfplan || status=$?
case "$status" in
  0) echo "No changes: nothing to apply." ;;
  2) tf apply -lock-timeout=120s ci.tfplan ;;
  *) exit "$status" ;;
esac
