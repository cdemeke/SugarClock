(function () {
  "use strict";
  const installSection = document.getElementById("install");
  const copy = document.querySelector(".copy-setup-link");
  const share = document.querySelector(".share-setup-link");
  // Keep in step with LOCALIZED_LANDING_LOCALES in scripts/build_i18n.py.
  const landingLocales = ["de", "es", "fr", "ar", "pt", "ru", "zh"];
  const ua = navigator.userAgent || "";
  const mobile =
    /Android|iPhone|iPad|iPod|Mobile/i.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  // Phones get the handoff even when their browser exposes Web Serial, as
  // Chrome for Android does: first-time setup is supported from a computer.
  const route = mobile ? "mobile" : "serial" in navigator ? "web_serial" : "unsupported_desktop";
  installSection.dataset.installRoute = route;
  document.getElementById("web-flash-card").hidden = route !== "web_serial";
  document.getElementById("mobile-install-card").hidden = route !== "mobile";
  document.getElementById("desktop-browser-card").hidden = route !== "unsupported_desktop";
  copy.hidden = false;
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

  const status = installSection.querySelector(".copy-status");

  // Only a link made on a phone is a handoff, so only it carries the marker.
  const setupLink = () => {
    const locale = landingLocales.includes(I18n.language) ? I18n.language + "/" : "";
    const marker = route === "mobile" ? "?from=setup-share" : "";
    return "https://sugarclock.com/" + locale + marker + "#install";
  };

  // Reports what actually happened. The link and the device are never included.
  const report = (method, outcome) => {
    document.dispatchEvent(new CustomEvent("sugarclock:handoff", { detail: { method, outcome, route } }));
  };

  // Leave the link on screen, selected, when the browser could not deliver it.
  const offerLink = (method, url) => {
    try {
      const message = document.createElement("span");
      I18n.text(message, "Automatic copying or sharing failed. Select and copy this link.");
      const input = document.createElement("input");
      input.value = url;
      input.readOnly = true;
      input.dir = "ltr";
      input.dataset.i18nAriaLabel = "Copy setup link";
      input.setAttribute("aria-label", I18n.t("Copy setup link"));
      I18n.text(status, "", false);
      status.replaceChildren(message, input);
      input.focus();
      input.select();
      report(method, "fallback");
    } catch {
      report(method, "error");
    }
  };

  copy.addEventListener("click", async () => {
    const url = setupLink();
    try {
      await navigator.clipboard.writeText(url);
    } catch {
      offerLink("copy", url);
      return;
    }
    I18n.text(status, "Setup link copied.");
    report("copy", "success");
  });

  if (route === "mobile" && typeof navigator.share === "function") {
    let sharing = false;
    share.hidden = false;
    share.addEventListener("click", async () => {
      // A second tap while the share sheet is open is not a second attempt.
      if (sharing) return;
      sharing = true;
      const url = setupLink();
      I18n.text(status, "", false);
      try {
        await navigator.share({
          title: "SugarClock",
          text: I18n.t("Use Chrome or Edge on a computer with a USB-C data cable."),
          url,
        });
        I18n.text(status, "Setup link shared. Open it on your computer.");
        report("share", "success");
      } catch (error) {
        if (error && error.name === "AbortError") {
          I18n.text(status, "Sharing cancelled. You can still copy the link.");
          report("share", "cancelled");
        } else {
          offerLink("share", url);
        }
      } finally {
        sharing = false;
      }
    });
  }
})();
