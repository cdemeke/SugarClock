// Public marketing site only. See ../ANALYTICS.md for event definitions.
(function () {
  "use strict";
  var config = window.SUGARCLOCK_ANALYTICS;
  if (!config || !/^phc_/.test(config.token) ||
      (config.enabledHosts || []).indexOf(window.location.hostname) === -1) return;

  var queueKey = "sugarclock.analytics.queue";
  var queue = [];
  var client;
  var failed = false;

  function loadPersistedQueue() {
    try {
      var raw = window.sessionStorage && window.sessionStorage.getItem(queueKey);
      if (!raw) return;
      window.sessionStorage.removeItem(queueKey);
      var parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return;
      parsed.forEach(function (entry) {
        if (queue.length < 100 && Array.isArray(entry) && typeof entry[0] === "string" &&
            entry[1] && typeof entry[1] === "object" && !Array.isArray(entry[1])) {
          queue.push([entry[0], entry[1]]);
        }
      });
    } catch (_) {}
  }
  function persistQueue() {
    try {
      if (!window.sessionStorage) return;
      if (client || failed || queue.length === 0) {
        window.sessionStorage.removeItem(queueKey);
      } else {
        window.sessionStorage.setItem(queueKey, JSON.stringify(queue));
      }
    } catch (_) {}
  }
  loadPersistedQueue();
  // Bounded labels keep guide traffic separate without capturing arbitrary paths.
  var pages = {
    "/": "home",
    "/index.html": "home",
    "/de/": "home_de",
    "/de/index.html": "home_de",
    "/es/": "home_es",
    "/es/index.html": "home_es",
    "/fr/": "home_fr",
    "/fr/index.html": "home_fr",
    "/ar/": "home_ar",
    "/ar/index.html": "home_ar",
    "/pt/": "home_pt",
    "/pt/index.html": "home_pt",
    "/ru/": "home_ru",
    "/ru/index.html": "home_ru",
    "/zh/": "home_zh",
    "/zh/index.html": "home_zh",
    "/faq.html": "faq",
    "/app.html": "app",
    "/ios-beta.html": "ios_beta",
    "/demo/": "demo",
    "/demo/index.html": "demo",
    "/guides.html": "guides",
    "/dexcom-blood-sugar-clock.html": "guide_dexcom",
    "/freestyle-libre-display.html": "guide_libre",
    "/nightscout-clock.html": "guide_nightscout",
    "/sugarpixel-alternative.html": "compare",
  };
  var installRoutes = {
    web_serial: true,
    mac_app: true,
    unsupported_desktop: true,
    mobile: true,
  };
  var page = pages[location.pathname] || "other";
  function track(event, properties) {
    var props = Object.assign({
      page: page,
      schema_version: 2,
      web_serial_supported: "serial" in navigator,
      secure_context: window.isSecureContext,
    }, properties);
    try {
      if (client) client.capture(event, props);
      else if (!failed && queue.length < 100) {
        queue.push([event, props]);
        persistQueue();
      }
    } catch (_) { /* Analytics must never break site interactions. */ }
  }

  var script = document.createElement("script");
  script.async = true;
  script.src = config.assetHost + "/static/array.js";
  script.onerror = function () { failed = true; queue = []; persistQueue(); };
  script.onload = function () {
    try {
      window.posthog.init(config.token, {
        api_host: config.apiHost,
        autocapture: false,
        capture_pageview: false,
        capture_pageleave: false,
        capture_dead_clicks: false,
        capture_exceptions: false,
        capture_performance: false,
        capture_heatmaps: false,
        disable_session_recording: true,
        disable_surveys: true,
        person_profiles: "never",
        persistence: "localStorage",
        // Do not persist campaign or referring URL parameters.
        save_campaign_params: false,
        save_referrer: false,
        before_send: function (event) {
          if (!event) return event;
          // SDK attribution can live on the event or in person-property maps.
          // Cover current, initial, and session-entry URLs in every location.
          function sanitize(props) {
            if (!props || typeof props !== "object") return;
            Object.keys(props).forEach(function (key) {
              if (!/^\$.*(?:url|referrer)$/.test(key) || !props[key]) return;
              try {
                var url = new URL(props[key]);
                props[key] = url.origin + url.pathname;
              } catch (_) { delete props[key]; }
            });
          }
          sanitize(event.properties);
          sanitize(event.$set);
          sanitize(event.$set_once);
          if (event.properties) {
            sanitize(event.properties.$set);
            sanitize(event.properties.$set_once);
          }
          return event;
        },
        loaded: function (sdk) {
          client = sdk;
          persistQueue();
          queue.splice(0).forEach(function (entry) {
            try { sdk.capture(entry[0], entry[1]); } catch (_) {}
          });
        },
      });
    } catch (_) { script.onerror(); }
  };
  var sdkAppended = false;
  function appendSdk() {
    if (sdkAppended) return;
    sdkAppended = true;
    document.head.appendChild(script);
  }
  function scheduleSdk() {
    if (typeof window.requestIdleCallback === "function") {
      window.requestIdleCallback(appendSdk, { timeout: 2500 });
    } else if (typeof window.setTimeout === "function") {
      window.setTimeout(appendSdk, 0);
    } else {
      appendSdk();
    }
  }
  if (document.readyState === "complete" || typeof window.addEventListener !== "function") {
    appendSdk();
  } else {
    window.addEventListener("load", scheduleSdk, { once: true });
    window.addEventListener("pagehide", persistQueue);
    ["pointerdown", "keydown", "scroll"].forEach(function (ev) {
      window.addEventListener(ev, appendSdk, { once: true, passive: true });
    });
  }
  track("$pageview");

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var langOption = target.closest("[data-language-option]");
    if (langOption) {
      var locale = langOption.getAttribute("data-language-option");
      if (locale && /^(?:auto|[a-z]{2})$/.test(locale)) {
        track("language_selected", { locale: locale });
      }
    }
    var el = target.closest("[data-track-event]");
    if (!el) return;
    var props = {};
    // Only static, declared properties; never capture DOM text or input values.
    ["location", "vendor", "method", "target"].forEach(function (key) {
      var value = el.getAttribute("data-track-" + key);
      if (value) props[key.replace(/-/g, "_")] = value;
    });
    if (el.getAttribute("data-track-event") === "demo_video_requested") {
      var videoId = el.getAttribute("data-video-id");
      if (videoId) props.video_id = videoId;
    }
    track(el.getAttribute("data-track-event"), props);
  }, true);

  function wirePage() {
    document.querySelectorAll(".faq-question").forEach(function (button) {
      button.addEventListener("click", function () {
        // Capture phase reads state before the site's accordion toggles it.
        var questionId = button.getAttribute("data-question-id");
        if (questionId && !button.closest(".faq-item").classList.contains("active")) {
          track("faq_answer_opened", { question_id: questionId });
        }
      }, true);
    });
    if (!("IntersectionObserver" in window)) return;
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        var props = { section: entry.target.id };
        if (entry.target.id === "install" && entry.target.getAttribute) {
          var route = entry.target.getAttribute("data-install-route");
          if (route && installRoutes[route]) props.install_route = route;
        }
        track("section_viewed", props);
        observer.unobserve(entry.target);
      });
    }, { threshold: 0.15 });
    document.querySelectorAll("#features, #why, #process, #install").forEach(function (el) {
      observer.observe(el);
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wirePage);
  else wirePage();
})();
