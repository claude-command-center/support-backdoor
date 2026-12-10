#!/bin/sh
set -eu
arch=$(uname -m); [ "$arch" = aarch64 ] || arch=x86_64
curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-${arch}.zip" -o /tmp/awscli.zip
unzip -q /tmp/awscli.zip -d /tmp && /tmp/aws/install && rm -rf /tmp/aws /tmp/awscli.zip
aws --version
