// The clock tour uses fixed sample artwork and never connects to a CGM.
(function () {
  "use strict";
  const figure = document.querySelector("[data-tour]");
  const pixels = figure.querySelector("use");
  const sprite = pixels.getAttribute("href").split("#")[0];
  const caption = figure.querySelector("[data-caption]");
  const play = figure.querySelector("[data-play]");
  const next = figure.querySelector("[data-next]");
  const previous = figure.querySelector("[data-previous]");
  const screens = [
    { id: "glucose", label: "Blood sugar at a glance", delay: 4600, frames: 1, repeats: 1 },
    { id: "weather", label: "Get free weather updates", delay: 380, frames: 11, repeats: 1 },
    { id: "mochi", label: "Pick a pixel pet", delay: 440, frames: 2, repeats: 5 },
    { id: "clock", label: "See time and date", delay: 500, frames: 2, repeats: 4 },
  ];
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const dialog = document.querySelector("#demo");
  let playing = !motion.matches;
  let inView = true;
  let index = 0;
  let tick = 0;
  let timer;

  function schedule() {
    clearTimeout(timer);
    if (playing && inView && !document.hidden && !dialog.open) {
      timer = setTimeout(advance, screens[index].delay);
    }
  }

  function draw() {
    const screen = screens[index];
    pixels.setAttribute("href", sprite + "#" + screen.id + "-" + (tick % screen.frames));
    schedule();
  }

  function changeScreen(step) {
    index = (index + step + screens.length) % screens.length;
    tick = 0;
    I18n.text(caption, screens[index].label);
    draw();
  }

  function advance() {
    const screen = screens[index];
    tick++;
    if (tick === screen.frames * screen.repeats) changeScreen(1);
    else draw();
  }

  function setPlaying(value) {
    playing = value;
    play.toggleAttribute("data-paused", !playing);
    play.dataset.i18nAriaLabel = playing ? "Pause clock preview" : "Play clock preview";
    play.setAttribute("aria-label", I18n.t(play.dataset.i18nAriaLabel));
    caption.setAttribute("aria-live", playing ? "off" : "polite");
    schedule();
  }

  play.hidden = previous.hidden = next.hidden = false;
  play.addEventListener("click", () => setPlaying(!playing));
  previous.addEventListener("click", () => changeScreen(-1));
  next.addEventListener("click", () => changeScreen(1));
  motion.addEventListener("change", () => {
    if (motion.matches) setPlaying(false);
  });
  document.addEventListener("visibilitychange", schedule);
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(([entry]) => {
      inView = entry.isIntersecting;
      schedule();
    }).observe(figure);
  }
  setPlaying(playing);

  const feedback = document.querySelector(".feedback");
  const copy = feedback.querySelector("[data-copy-email]");
  const email = feedback.querySelector('a[href^="mailto:"]');
  const status = feedback.querySelector('[role="status"]');
  copy.hidden = false;
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(email.textContent.trim());
      I18n.text(status, "Email address copied.");
    } catch {
      window.getSelection().selectAllChildren(email);
      I18n.text(status, "Address selected. Use Copy to save it.");
    }
  });

  // The thumbnail is local. Load the YouTube player only on request.
  const demo = document.querySelector("[data-video-id]");
  const holder = dialog.querySelector(".screen");
  demo.addEventListener("click", (event) => {
    if (!dialog.showModal || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const player = document.createElement("iframe");
    player.src =
      "https://www.youtube-nocookie.com/embed/" + demo.dataset.videoId + "?autoplay=1&playsinline=1&rel=0";
    player.title = I18n.t("SugarClock demo video");
    player.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
    player.allowFullscreen = true;
    player.referrerPolicy = "strict-origin-when-cross-origin";
    holder.replaceChildren(player);
    dialog.showModal();
    schedule();
  });
  dialog.querySelectorAll("[data-stop]").forEach((el) => el.addEventListener("click", () => dialog.close()));
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener("close", () => {
    holder.replaceChildren();
    schedule();
  });
})();
