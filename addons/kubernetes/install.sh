#!/bin/sh
set -eu
K8S_MINOR="${K8S_MINOR:-v1.34}"
curl -fsSL "https://pkgs.k8s.io/core:/stable:/${K8S_MINOR}/deb/Release.key" | gpg --dearmor -o /usr/share/keyrings/kubernetes.gpg
echo "deb [signed-by=/usr/share/keyrings/kubernetes.gpg] https://pkgs.k8s.io/core:/stable:/${K8S_MINOR}/deb/ /" > /etc/apt/sources.list.d/kubernetes.list
apt-get update -qq && apt-get install -y -qq kubectl >/dev/null && rm -rf /var/lib/apt/lists/*
curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash >/dev/null
kubectl version --client >/dev/null && helm version --short
