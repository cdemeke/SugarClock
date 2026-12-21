(function () {
  "use strict";
  const installSection = document.getElementById("install");
  const copy = document.querySelector(".copy-setup-link");
  const ua = navigator.userAgent || "";
  const mobile =
    /Android|iPhone|iPad|iPod|Mobile/i.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  const route = "serial" in navigator ? "web_serial" : mobile ? "mobile" : "unsupported_desktop";
  installSection.dataset.installRoute = route;
  document.getElementById("web-flash-card").hidden = route !== "web_serial";
  document.getElementById("mobile-install-card").hidden = route !== "mobile";
  document.getElementById("desktop-browser-card").hidden = route !== "unsupported_desktop";
  copy.hidden = false;
  copy.dataset.trackLocation = {
    web_serial: "install_web",
    mobile: "install_mobile",
    unsupported_desktop: "install_desktop_browser",
  }[route];
  // Load ESP Web Tools lazily only when Web Serial is available, keeping the
  // activate button disabled until the custom element is upgraded and ready.
  if (route === "web_serial") {
    const activateBtn = document.getElementById("web-install-activate");
    const statusEl = document.getElementById("web-install-status");
    const retryWrap = document.getElementById("web-install-retry-wrap");
    const retryBtn = document.getElementById("web-install-retry");
    const installerUrl = "https://unpkg.com/esp-web-tools@10/dist/web/install-button.js?module";
    let state = "idle"; // idle | loading | ready | error
    let activeScript = null;
    let loadTimer = null;

    const markReady = () => {
      state = "ready";
      if (loadTimer) {
        clearTimeout(loadTimer);
        loadTimer = null;
      }
      if (activateBtn) {
        activateBtn.disabled = false;
        activateBtn.setAttribute("aria-busy", "false");
      }
      if (statusEl) I18n.text(statusEl, "", false);
      if (retryWrap) retryWrap.hidden = true;
    };

    const markError = () => {
      if (state === "ready") return;
      state = "error";
      if (loadTimer) {
        clearTimeout(loadTimer);
        loadTimer = null;
      }
      if (activateBtn) {
        activateBtn.disabled = true;
        activateBtn.setAttribute("aria-busy", "false");
      }
      if (statusEl)
        I18n.text(statusEl, "Could not load the browser installer. Check your connection or retry below.");
      if (retryWrap) retryWrap.hidden = false;
    };

    const loadInstaller = (forceRetry = false) => {
      if (state === "ready") return;
      if (state === "loading" && !forceRetry) return;
      if (window.customElements && customElements.get("esp-web-install-button")) {
        markReady();
        return;
      }
      state = "loading";
      if (activateBtn) {
        activateBtn.disabled = true;
        activateBtn.setAttribute("aria-busy", "true");
      }
      if (statusEl) I18n.text(statusEl, "Preparing browser installer…");
      if (retryWrap) retryWrap.hidden = true;
      if (activeScript) {
        activeScript.remove();
        activeScript = null;
      }
      if (loadTimer) clearTimeout(loadTimer);
      loadTimer = setTimeout(() => {
        if (state === "loading") markError();
      }, 12000);

      const s = document.createElement("script");
      s.type = "module";
      s.src = forceRetry ? installerUrl + "&retry=" + Date.now() : installerUrl;
      s.onerror = markError;
      activeScript = s;
      document.head.appendChild(s);

      if (window.customElements && customElements.whenDefined) {
        customElements.whenDefined("esp-web-install-button").then(() => {
          requestAnimationFrame(markReady);
        });
      } else {
        s.onload = markReady;
      }
    };

    if (retryBtn) retryBtn.addEventListener("click", () => loadInstaller(true));
    document.querySelectorAll('a[href="#install"]').forEach((link) => {
      link.addEventListener("click", () => loadInstaller(false));
    });

    if (window.location.hash === "#install") {
      loadInstaller(false);
    } else if ("IntersectionObserver" in window && installSection) {
      const io = new IntersectionObserver(
        (entries) => {
          if (entries.some((e) => e.isIntersecting)) {
            loadInstaller(false);
            io.disconnect();
          }
        },
        { rootMargin: "350px 0px" },
      );
      io.observe(installSection);
    } else {
      loadInstaller(false);
    }
    const installBtn = document.getElementById("install-btn");
    if (installBtn) installBtn.addEventListener("pointerenter", () => loadInstaller(false), { once: true });
  }

  copy.addEventListener("click", async () => {
    const status = installSection.querySelector(".copy-status");
    const url = "https://sugarclock.com/#install";
    try {
      await navigator.clipboard.writeText(url);
      I18n.text(status, "Setup link copied.");
    } catch {
      const input = document.createElement("input");
      input.value = url;
      input.readOnly = true;
      input.setAttribute("aria-label", I18n.t("Copy setup link"));
      I18n.text(status, "", false);
      status.replaceChildren(input);
      input.focus();
      input.select();
    }
  });
})();
