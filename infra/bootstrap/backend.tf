# State lives in the bucket this stack creates (state.tf). Partial configuration: the
# bucket name, which includes the account ID, stays in a local backend.hcl (see README).
terraform {
  backend "s3" {
    key          = "bootstrap/terraform.tfstate"
    region       = "us-east-2"
    encrypt      = true
    use_lockfile = true
  }
}
