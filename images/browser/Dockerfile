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
 # Chromium windows can't be narrower than ~500 px: on phones lay noVNC out 500 px wide (the phone
 # scales it to fit), so the remote desktop it asks for is never narrower than the browser window.
 && sed -i 's#^\( *\)<meta name="viewport".*#&\n\1<script>if (Math.min(screen.width, innerWidth) < 500) document.querySelector("meta[name=viewport]").setAttribute("content", "width=500, user-scalable=no");</script>#' \
      /usr/share/novnc/vnc.html \
 && grep -q 'width=500' /usr/share/novnc/vnc.html && grep -q 'class="Chromium"' /etc/xdg/openbox/rc.xml
COPY entrypoint.sh /usr/local/bin/cmdpost-browser
COPY policies.json /etc/chromium/policies/managed/cmdpost.json
RUN chmod 755 /usr/local/bin/cmdpost-browser && chmod 777 /etc/chromium/policies/managed
USER browser
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/usr/local/bin/cmdpost-browser"]
