#!/usr/bin/env bash
# Emergency stop for the public site: disables the CloudFront distribution in one step. A
# disabled distribution serves nothing, so a request flood stops costing. It takes a few
# minutes to reach every edge.
#
#   infra/site/emergency-stop.sh            # with `aws login --profile portfolio` first
#
# To keep it off, set `enabled = false` (variables.tf) and push before the next deploy, or
# the pipeline turns it back on. To turn it on again: `enabled = true` and push.
set -euo pipefail

COMMENT="Portfolio: landing page and explained replays." # must match main.tf
profile="${AWS_PROFILE:-portfolio}"

id="$(aws cloudfront list-distributions --profile "$profile" \
  --query "DistributionList.Items[?Comment=='$COMMENT'].Id | [0]" --output text)"
[ -n "$id" ] && [ "$id" != "None" ] || { echo "no site distribution found" >&2; exit 1; }

dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
aws cloudfront get-distribution-config --id "$id" --profile "$profile" --output json >"$dir/current.json"
python3 -I - "$dir" <<'PY'
import json, sys
folder = sys.argv[1]
current = json.load(open(f"{folder}/current.json"))
config = current["DistributionConfig"]
config["Enabled"] = False
json.dump(config, open(f"{folder}/config.json", "w"))
open(f"{folder}/etag", "w").write(current["ETag"])
PY
aws cloudfront update-distribution --id "$id" --profile "$profile" \
  --if-match "$(cat "$dir/etag")" --distribution-config "file://$dir/config.json" \
  --query "Distribution.Status" --output text >/dev/null
echo "Distribution $id disabled. Set enabled = false in infra/site before the next deploy."
