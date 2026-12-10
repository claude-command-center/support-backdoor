---
name: aws
description: Work in the client's AWS accounts with the AWS CLI v2 from the cmdpost box. Use for any AWS task (EC2, S3, IAM, backups, costs).
---
# AWS on a cmdpost box
- Sign in with IAM Identity Center: `aws configure sso` (once, saved in ~/.aws/config) then
  `aws sso login --use-device-code --profile <p>`. Give the human the URL and code; they approve it on
  their phone (MFA). Never ask for access keys or passwords.
- SSO caches are wiped when the cmdpost session ends; sign in again in the next session.
- Read first (`describe-*`, `list-*`, `get-*`). Before any change (security groups, IAM, deletes, S3
  policies) show the exact command and wait for an explicit OK.
