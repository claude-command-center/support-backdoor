#!/bin/sh
set -eu
npm install -g --no-fund --no-audit @bitwarden/cli >/dev/null && npm cache clean --force
bw --version
