---
name: terraform
description: Plan and apply Terraform for the client's infrastructure from the cmdpost box.
---
# Terraform on a cmdpost box
- Work in /work/<repo>. Always `terraform plan -out=tfplan` and show the summary; `apply tfplan` only
  after an explicit OK. Never run `destroy` or `-auto-approve` on your own.
