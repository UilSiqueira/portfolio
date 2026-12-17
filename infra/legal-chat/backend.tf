# State in the bootstrap bucket, under the prefix the GitHub deploy role may write
# ("projects/"). Partial configuration: the bucket name stays in a local backend.hcl.
terraform {
  backend "s3" {
    key          = "projects/legal-chat/terraform.tfstate"
    region       = "us-east-2"
    encrypt      = true
    use_lockfile = true
  }
}
