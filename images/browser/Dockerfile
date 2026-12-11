# cmdpost browser: Chromium on a virtual display, shown to the human with noVNC
# (behind tailscale serve) and driven by Claude over CDP, in the SAME browser.
FROM debian:bookworm-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      chromium tigervnc-standalone-server novnc websockify socat x11-utils openbox tini jq procps \
      fonts-liberation fonts-noto-core fonts-noto-color-emoji ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -u 10002 -m browser \
 && ln -sf /usr/share/novnc/vnc.html /usr/share/novnc/index.html \
 # Chromium always fills the screen, so when a phone resizes the remote desktop the page follows.
 && sed -i 's#</applications>#<application class="Chromium" type="normal"><decor>no</decor><maximized>yes</maximized></application>\n</applications>#' \
      /etc/xdg/openbox/rc.xml \
 && grep -q 'class="Chromium"' /etc/xdg/openbox/rc.xml
COPY entrypoint.sh /usr/local/bin/cmdpost-browser
COPY mobile-mode.py /usr/local/bin/cmdpost-mobile-mode
COPY policies.json /etc/chromium/policies/managed/cmdpost.json
RUN chmod 755 /usr/local/bin/cmdpost-browser /usr/local/bin/cmdpost-mobile-mode && chmod 777 /etc/chromium/policies/managed
USER browser
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/usr/local/bin/cmdpost-browser"]
