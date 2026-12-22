# Stack: site

The public site (ADR-0016): the landing page (`site/`) and the two explained replays
(`/demos/kafka/`, `/demos/redis/`), static files in a private S3 bucket behind
CloudFront's default domain. See `main.tf` for the paths, headers and what is left out on
purpose (WAF, TLS minimum, access logs).

**Deploy:** every push to `main` runs the CI job `deploy-site` after the checks and the
chat's deploy pass: `infra/gha-apply.sh site` (plan, and apply when there are changes) as
`portfolio-gha-deploy` through OIDC. What that role may do is set in
`infra/bootstrap/site.tf`. The files are Terraform objects, so a changed page is a
changed object; browsers and CloudFront keep each file 5 minutes.

`config.json` (the chat's and the agent's addresses and the public contact) is written from
their stacks' state and the SSM contact parameter; all are sensitive, so the plan in
the CI logs does not show them.

By hand, for a fix:

```sh
cp infra/site/terraform.tfvars.example infra/site/terraform.tfvars   # fill in
cp infra/bootstrap/backend.hcl infra/site/backend.hcl                # same bucket
infra/tf.sh site init -backend-config=backend.hcl
infra/tf.sh site plan -out=site.tfplan
infra/tf.sh site apply site.tfplan
infra/tf.sh site output -raw url
```

**Emergency stop** (a request flood on the bill, see ADR-0016): after
`aws login --profile portfolio`, run `infra/site/emergency-stop.sh`. It disables the
distribution, which stops serving within minutes. Then set `enabled = false` in
`variables.tf` and push, or the next deploy turns the site back on; `true` and a push
bring it back.

Preview locally, without AWS: `python3 -m http.server -d site` (the chat links wait for
`config.json`; the demo pages are served by `make demo` in their projects).
