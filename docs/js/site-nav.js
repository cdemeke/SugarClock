// Accessible mobile menu toggle shared across public marketing pages.
(function () {
  "use strict";
  function t(text) {
    return window.I18n && typeof window.I18n.t === "function" ? window.I18n.t(text) : text;
  }

  function init() {
    document.querySelectorAll(".site-nav").forEach(function (nav) {
      var toggle = nav.querySelector(".nav-toggle");
      var links = nav.querySelector(".nav-links");
      if (!toggle || !links) return;

      function setOpen(open, restoreFocus) {
        nav.classList.toggle("is-open", open);
        toggle.setAttribute("aria-expanded", String(open));
        toggle.setAttribute("aria-label", t(open ? "Close navigation" : "Open navigation"));
        if (!open && restoreFocus) toggle.focus();
      }

      toggle.addEventListener("click", function () {
        setOpen(!nav.classList.contains("is-open"), false);
      });

      links.querySelectorAll("a").forEach(function (link) {
        link.addEventListener("click", function () { setOpen(false, false); });
      });

      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && nav.classList.contains("is-open")) {
          setOpen(false, true);
        }
      });

      document.addEventListener("pointerdown", function (event) {
        if (nav.classList.contains("is-open") && !nav.contains(event.target)) {
          setOpen(false, false);
        }
      });

      window.addEventListener("resize", function () {
        if (window.innerWidth > 620 && nav.classList.contains("is-open")) {
          setOpen(false, false);
        }
      });

      document.addEventListener("languagechange", function () {
        var open = nav.classList.contains("is-open");
        toggle.setAttribute("aria-label", t(open ? "Close navigation" : "Open navigation"));
      });
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
