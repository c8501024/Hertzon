/* Recordings of the Hertzon window: play while they are on screen, unless the system asks for less motion. */
(function () {
  "use strict";
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches || !("IntersectionObserver" in window)) return;
  document.querySelectorAll(".rec video").forEach(function (v) {
    var stopped = false, own = false;                 // stopped by the visitor: do not start again
    v.addEventListener("pause", function () { if (!own && !v.ended) stopped = true; own = false; });
    v.addEventListener("play", function () { stopped = false; });
    new IntersectionObserver(function (es) {
      if (es[0].isIntersecting) { if (!stopped) v.play().catch(function () {}); }
      else if (!v.paused) { own = true; v.pause(); }
    }, { threshold: 0.35 }).observe(v);
  });
})();
