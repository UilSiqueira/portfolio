#!/usr/bin/env bash
# Run Terraform in the pinned image with the `portfolio` profile's temporary credentials
# (from `aws login`). The credentials go straight into the container's environment: they
# are never printed or written to disk. The whole repo is mounted, so a stack can read build
# outputs such as projects/legal-chat/build/lambda.zip.
#
#   infra/tf.sh bootstrap plan
#   infra/tf.sh bootstrap apply      # Claude Code asks before running this
set -euo pipefail

IMAGE="ghcr.io/uilsiqueira/mirror/terraform:1.17.2@sha256:6e9c1e647c31a960dc9b59e13272f9111d90010c10b717f77ffb324767660475"
stack="${1:?usage: infra/tf.sh <stack> <terraform args...>}"
shift
root="$(cd "$(dirname "$0")/.." && pwd)"
[ -d "$root/infra/$stack" ] || { echo "no stack at infra/$stack" >&2; exit 1; }

tty=()
[ -t 0 ] && tty=(-it)
exec docker run --rm "${tty[@]}" \
  -u "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$root:/repo" -w "/repo/infra/$stack" \
  --env-file <(aws configure export-credentials --profile portfolio --format env-no-export) \
  -e AWS_REGION=us-east-2 \
  "$IMAGE" "$@"
