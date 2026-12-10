---
name: kubernetes
description: Operate the client's Kubernetes clusters with kubectl and helm from the cmdpost box.
---
# Kubernetes on a cmdpost box
- Kubeconfigs live in ~/.kube/config; prefer OIDC/exec logins that expire over static tokens.
- Always pass `--context` explicitly. Read first (`get`, `describe`, `logs`); before `apply`, `delete`,
  `scale`, `rollout restart` or `helm upgrade` show the exact command and wait for an explicit OK.
