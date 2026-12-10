# cmdpost claude: Claude Code CLI as a remote environment (Remote Control),
# Playwright MCP pointed at the shared browser, helper commands and add-ons.
# Build context = repo root (needs addons/).
FROM node:22-bookworm-slim
ARG CLAUDE_CODE_VERSION=2.1.341
ARG PLAYWRIGHT_MCP_VERSION=0.0.87
ARG CMDPOST_ADDONS=""
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl git jq openssh-client tmux less ripgrep python3 procps tini \
      iputils-ping dnsutils netcat-openbsd unzip gnupg lsb-release \
 && rm -rf /var/lib/apt/lists/*
RUN npm install -g --no-fund --no-audit \
      "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" "@playwright/mcp@${PLAYWRIGHT_MCP_VERSION}" \
 && npm cache clean --force

# Add-ons are installed at build time (reproducible): `cmdpost add <name>` rebuilds this image.
COPY addons /opt/cmdpost/addons
RUN set -e; for a in $(echo "$CMDPOST_ADDONS" | tr ',' ' '); do \
      [ -f "/opt/cmdpost/addons/$a/install.sh" ] || { echo "unknown add-on: $a"; exit 1; }; \
      echo "== add-on $a"; sh "/opt/cmdpost/addons/$a/install.sh"; \
    done; echo "$CMDPOST_ADDONS" > /opt/cmdpost/addons.installed

COPY images/claude/bin/ /usr/local/bin/
COPY images/claude/hooks/ /opt/cmdpost/hooks/
COPY images/claude/managed-settings.json /etc/claude-code/managed-settings.json
COPY images/claude/CLAUDE.md /opt/cmdpost/CLAUDE.md
COPY images/claude/entrypoint.sh /usr/local/bin/cmdpost-claude
RUN chmod 755 /usr/local/bin/* /opt/cmdpost/hooks/* \
 && useradd -u 10003 -m -s /bin/bash agent \
 && mkdir -p /work && chown agent:agent /work
USER agent
WORKDIR /work
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/usr/local/bin/cmdpost-claude"]
