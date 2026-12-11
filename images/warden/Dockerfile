# cmdpost warden: session gate, SSH CA, SSH key vault, audit log. Python stdlib only.
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssh-client tini \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -u 10001 -m warden \
 && mkdir -p /data /run/cmdpost /run/cmdpost-agent && chown warden:warden /data /run/cmdpost /run/cmdpost-agent
COPY warden.py ui.html /app/
USER warden
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python3", "-u", "/app/warden.py"]
HEALTHCHECK --interval=30s --timeout=5s CMD python3 /app/warden.py ctl status >/dev/null || exit 1
