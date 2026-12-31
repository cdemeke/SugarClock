// Public marketing site only. See ../ANALYTICS.md for event definitions.
(function () {
  "use strict";
  var config = window.SUGARCLOCK_ANALYTICS;
  if (!config || !/^phc_/.test(config.token) ||
      (config.enabledHosts || []).indexOf(window.location.hostname) === -1) return;

  var queueKey = "sugarclock.analytics.queue";
  var entryKey = "sugarclock.analytics.entry";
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
          queue.push([entry[0], entry[1], typeof entry[2] === "number" ? entry[2] : undefined]);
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
    "/guides.html": "guides",
    "/dexcom-blood-sugar-clock.html": "guide_dexcom",
    "/freestyle-libre-display.html": "guide_libre",
    "/nightscout-clock.html": "guide_nightscout",
    "/sugarpixel-alternative.html": "compare",
  };
  var installRoutes = {
    web_serial: true,
    unsupported_desktop: true,
    mobile: true,
  };
  var page = pages[location.pathname] || "other";

  // Entry source is a fixed label. The referring address itself is never kept.
  var sourceHosts = [
    [/^(?:www\.)?google\.(?:com|[a-z]{2}|com?\.[a-z]{2})$|^com\.google\.android\.googlequicksearchbox$/, "google"],
    [/^(?:www\.|cn\.)?bing\.com$/, "bing"],
    [/^(?:www\.|html\.|lite\.)?duckduckgo\.com$/, "duckduckgo"],
    [/^(?:[a-z]{1,2}\.)?search\.yahoo\.com$/, "yahoo"],
    [/^(?:www\.)?ecosia\.org$/, "ecosia"],
    [/^search\.brave\.com$/, "brave"],
    [/^(?:www\.)?baidu\.com$|^m\.baidu\.com$/, "baidu"],
    [/^(?:www\.)?(?:yandex\.(?:ru|com)|ya\.ru)$/, "yandex"],
    [/^(?:[a-z0-9-]+\.)?reddit\.com$|^com\.reddit\.frontpage$/, "reddit"],
    [/^(?:[a-z0-9-]+\.)?facebook\.com$/, "facebook"],
    [/^(?:[a-z0-9-]+\.)?instagram\.com$/, "instagram"],
    [/^(?:(?:www\.|mobile\.)?(?:x|twitter)\.com|t\.co)$/, "x"],
    [/^(?:(?:www\.|m\.)?youtube\.com|youtu\.be)$/, "youtube"],
    [/^(?:(?:[a-z]{2,3}\.)?linkedin\.com|lnkd\.in)$/, "linkedin"],
    [/^(?:www\.)?tiktok\.com$/, "tiktok"],
    [/^news\.ycombinator\.com$/, "hacker_news"],
    [/^(?:www\.)?github\.com$/, "github"],
  ];
  // PostHog's built-in traffic reports use domains. Normalize variants (e.g.
  // old.reddit.com) to fixed public names, never the actual referring URL.
  var sourceDomains = {
    google: "google.com", bing: "bing.com", duckduckgo: "duckduckgo.com",
    yahoo: "yahoo.com", ecosia: "ecosia.org", brave: "search.brave.com",
    baidu: "baidu.com", yandex: "yandex.com", reddit: "reddit.com",
    facebook: "facebook.com", instagram: "instagram.com", x: "x.com",
    youtube: "youtube.com", linkedin: "linkedin.com", tiktok: "tiktok.com",
    hacker_news: "news.ycombinator.com", github: "github.com", direct: "$direct",
  };
  var entrySources = sourceHosts.map(function (pair) { return pair[1]; }).concat("other", "direct", "unknown");
  function isSiteHost(host) {
    return host === window.location.hostname || config.enabledHosts.indexOf(host) !== -1;
  }
  function readEntrySource() {
    var source = "direct";
    var internal = false;
    try {
      if (document.referrer) {
        var host = new URL(document.referrer).hostname.toLowerCase();
        internal = isSiteHost(host);
        var known = sourceHosts.filter(function (pair) { return pair[0].test(host); })[0];
        source = known ? known[1] : "other";
      }
    } catch (_) { source = "unknown"; }
    try {
      if (internal) {
        var stored = window.sessionStorage.getItem(entryKey);
        return entrySources.indexOf(stored) !== -1 ? stored : "unknown";
      }
      window.sessionStorage.setItem(entryKey, source);
    } catch (_) {
      if (internal) return "unknown";
    }
    return source;
  }
  var entrySource = readEntrySource();

  // With campaign and referrer persistence off, the SDK still stores the full
  // referrer and landing URL (localStorage) and search terms (sessionStorage).
  // Remove them after use.
  function forgetSdkAttribution() {
    try { client.unregister("$client_session_props"); } catch (_) {}
    ["ph_keyword", "$search_engine"].forEach(function (key) {
      try { client.unregister_for_session(key); } catch (_) {}
    });
  }
  function send(event, props, time) {
    // Keep the original time so SDK load delay does not shorten visits.
    try { client.capture(event, props, time ? { timestamp: new Date(time) } : undefined); } catch (_) {}
    forgetSdkAttribution();
  }
  function track(event, properties) {
    var props = Object.assign({
      page: page,
      entry_source: entrySource,
      schema_version: 2,
      web_serial_supported: "serial" in navigator,
      secure_context: window.isSecureContext,
    }, properties);
    // A queued visit may be delivered on the next page. Keep its own public
    // path, never arbitrary paths, query parameters or fragments.
    if (page !== "other") {
      props.$pathname = location.pathname;
      props.$current_url = "https://" + window.location.hostname + location.pathname;
    }
    if (client) send(event, props);
    else if (!failed && queue.length < 100) {
      queue.push([event, props, Date.now()]);
      persistQueue();
    }
  }

  var privateKeys = /(?:utm_[a-z0-9_]+|gad_[a-z0-9_]+|mc_cid|gclid|gclsrc|dclid|gbraid|wbraid|fbclid|msclkid|twclid|li_fat_id|igshid|ttclid|rdt_cid|epik|qclid|sccid|oppref|bfcid|irclid|_kx|ph_keyword|referring_domain)$/i;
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
              // Campaign tags, search terms and referring domains are never sent.
              if (privateKeys.test(key)) { delete props[key]; return; }
              if (!/^\$.*(?:url|referrer)$/.test(key) || !props[key]) return;
              try {
                var url = new URL(props[key]);
                if (/referrer$/.test(key) && !isSiteHost(url.hostname)) delete props[key];
                else props[key] = url.origin + url.pathname;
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
          var props = event.properties;
          if (props && Object.prototype.hasOwnProperty.call(sourceDomains, props.entry_source)) {
            props.$referring_domain = props.$session_entry_referring_domain = sourceDomains[props.entry_source];
          }
          return event;
        },
        loaded: function (sdk) {
          client = sdk;
          persistQueue();
          forgetSdkAttribution();
          queue.splice(0).forEach(function (entry) {
            send(entry[0], entry[1], entry[2]);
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
  // The only query parameter read: the fixed marker on a shared setup link,
  // counted when it is opened on a computer.
  function pageviewProperties() {
    var ua = navigator.userAgent || "";
    var mobile = /Android|iPhone|iPad|iPod|Mobile/i.test(ua) ||
      (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
    if (mobile || page.indexOf("home") !== 0 || window.location.hash !== "#install" ||
        new URLSearchParams(window.location.search).get("from") !== "setup-share") return {};
    return { handoff_source: "setup_share" };
  }
  track("$pageview", pageviewProperties());

  // Reported by the installer section. Only these exact values are recorded.
  var handoffValues = {
    method: ["copy", "share"],
    outcome: ["success", "fallback", "cancelled", "error"],
    route: Object.keys(installRoutes),
  };
  document.addEventListener("sugarclock:handoff", function (event) {
    var detail = event && event.detail;
    if (!detail) return;
    var props = {};
    var valid = Object.keys(handoffValues).every(function (key) {
      props[key] = detail[key];
      return handoffValues[key].indexOf(props[key]) !== -1;
    });
    if (valid) track("setup_handoff", props);
  });

  // Visible time only, at most three events per page load. Counting one-second
  // ticks means a sleeping computer or hidden tab does not add time.
  var milestones = [10, 30, 60];
  var visibleSeconds = 0;
  var timer = null;
  function scheduleTick() {
    if (timer === null && milestones.length && document.visibilityState === "visible") {
      timer = window.setTimeout(tick, 1000);
    }
  }
  function tick() {
    timer = null;
    if (document.visibilityState !== "visible") return;
    visibleSeconds += 1;
    if (visibleSeconds === milestones[0]) {
      track("page_engaged", { engaged_seconds: milestones.shift() });
    }
    scheduleTick();
  }
  if (typeof window.setTimeout === "function") {
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") scheduleTick();
      else if (timer !== null) {
        window.clearTimeout(timer);
        timer = null;
      }
    });
    scheduleTick();
  }

  var downloadLocations = ["home_features", "app_hero", "app_bottom", "guide_intro", "comparison"];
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
    var eventName = el.getAttribute("data-track-event");
    if (eventName === "app_download_clicked") {
      var platform = el.getAttribute("data-track-platform");
      var placement = el.getAttribute("data-track-location");
      if (platform === "android" && downloadLocations.indexOf(placement) !== -1) {
        track(eventName, { platform: platform, location: placement });
      }
      return;
    }
    var props = {};
    // Only static, declared properties; never capture DOM text or input values.
    ["location", "vendor", "method", "target"].forEach(function (key) {
      var value = el.getAttribute("data-track-" + key);
      if (value) props[key.replace(/-/g, "_")] = value;
    });
    if (eventName === "demo_video_requested") {
      var videoId = el.getAttribute("data-video-id");
      if (videoId) props.video_id = videoId;
    }
    track(eventName, props);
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
