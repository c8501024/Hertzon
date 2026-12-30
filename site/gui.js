/* Film strip of the Hertzon window: the buttons, a swipe or the arrow keys move it; it moves on by itself until the
   visitor takes over. */
(function () {
  "use strict";
  var g = document.getElementById("gui"), strip = g.querySelector(".gui-strip"), cap = g.querySelector("figcaption"),
    tabs = Array.from(g.querySelectorAll("button")), calm = matchMedia("(prefers-reduced-motion: reduce)").matches,
    now = 0, target = -1, timer = 0, seen = false, over = false;

  // all pictures are fetched once the page itself is there, so that no click has to wait for one
  function load() {
    strip.querySelectorAll("img[data-src]").forEach(function (i) {
      i.src = i.dataset.src;
      i.removeAttribute("data-src");
      i.decode().catch(function () {});
    });
  }
  if (document.readyState === "complete") load(); else addEventListener("load", load);

  function mark(n) {
    if (n === now) return;
    now = n;
    tabs.forEach(function (b, i) { if (i === n) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current"); });
    cap.textContent = tabs[n].dataset.cap;
  }
  function go(n) {
    load();
    n = (n + tabs.length) % tabs.length;
    target = n;
    mark(n);
    strip.scrollTo({ left: n * strip.clientWidth, behavior: calm ? "auto" : "smooth" });
  }
  function stop() { clearInterval(timer); }                    // the visitor has taken over

  strip.addEventListener("scroll", function () {
    var n = Math.round(strip.scrollLeft / strip.clientWidth);
    if (target >= 0) { if (n === target) target = -1; return; }  // on the way to a chosen picture
    mark(n);
  }, { passive: true });
  tabs.forEach(function (b, i) { b.addEventListener("click", function () { stop(); go(i); }); });
  strip.addEventListener("keydown", function (e) {
    var d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (d) { e.preventDefault(); stop(); go(now + d); }
  });
  function taken() { target = -1; stop(); }
  strip.addEventListener("pointerdown", taken);
  strip.addEventListener("wheel", function (e) { if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) taken(); }, { passive: true });
  g.addEventListener("pointerenter", function () { over = true; });
  g.addEventListener("pointerleave", function () { over = false; });
  addEventListener("resize", function () { strip.scrollTo({ left: now * strip.clientWidth, behavior: "instant" }); });

  if (calm || !("IntersectionObserver" in window)) return;
  new IntersectionObserver(function (es) { seen = es[0].isIntersecting; }, { threshold: 0.5 }).observe(strip);
  timer = setInterval(function () { if (seen && !over && !document.hidden) go(now + 1); }, 5000);
})();
