// Gallery slideshow for one screen. Reads /playlist/<screen>.json (written by the launcher)
// every 15 s and crossfades through /images/<file>. No external resources.
(function () {
  "use strict";
  var screen = new URLSearchParams(location.search).get("screen") === "right" ? "right" : "left";
  var slides = [document.getElementById("a"), document.getElementById("b")];
  var empty = document.getElementById("empty");
  var list = [], seconds = 10, idx = -1, front = 0, timer = null;

  function loadPlaylist() {
    return fetch("/playlist/" + screen + ".json", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (p) {
        if (!p) return;
        var names = Array.isArray(p.images) ? p.images : [];
        seconds = Math.min(120, Math.max(3, p.slide_seconds | 0 || 10));
        if (names.join("|") !== list.join("|")) {
          list = names;
          if (idx >= list.length) idx = -1;
          if (!timer) next();
        }
        empty.style.display = list.length ? "none" : "flex";
        if (!list.length) slides.forEach(function (s) { s.classList.remove("show"); });
      })
      .catch(function () { /* keep current slides */ });
  }

  function next(skips) {
    clearTimeout(timer);
    timer = null;
    if (!list.length) { timer = setTimeout(next, 3000); return; }
    skips = skips || 0;
    idx = (idx + 1) % list.length;
    var back = slides[1 - front];
    var img = new Image();
    img.onload = function () {
      back.src = img.src;
      back.classList.add("show");
      slides[front].classList.remove("show");
      front = 1 - front;
      timer = setTimeout(next, seconds * 1000);
    };
    img.onerror = function () {  // skip an image that fails to load
      if (skips + 1 < list.length) next(skips + 1);
      else timer = setTimeout(next, 5000);
    };
    img.src = "/images/" + encodeURIComponent(list[idx]);
  }

  loadPlaylist();
  setInterval(loadPlaylist, 15000);
})();
