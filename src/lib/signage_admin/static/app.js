// Signavela admin: progressive enhancements only; every form also works without JavaScript.
// (Inline scripts and style attributes are blocked by the Content-Security-Policy, so all
// behaviour and computed positions live here.)
(function () {
  "use strict";
  var csrf = document.body.getAttribute("data-csrf");
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  // Timeline bars and the "now" marker on the dashboard (positions in % of 24 h).
  $$("[data-left]").forEach(function (el) {
    el.style.left = el.getAttribute("data-left") + "%";
    if (el.hasAttribute("data-width")) el.style.width = el.getAttribute("data-width") + "%";
  });

  // Page tabs on a phone: scroll the current tab into view, and fade the right edge while more
  // tabs are hidden there.
  $$("[data-tabs]").forEach(function (nav) {
    var cur = nav.querySelector("[aria-current]");
    if (cur && nav.scrollWidth > nav.clientWidth) {
      nav.scrollLeft = Math.max(0, cur.offsetLeft - (nav.clientWidth - cur.offsetWidth) / 2);
    }
    var edge = function () {
      nav.classList.toggle("more", nav.scrollLeft + nav.clientWidth < nav.scrollWidth - 4);
    };
    nav.addEventListener("scroll", edge, { passive: true });
    window.addEventListener("resize", edge);
    edge();
  });

  // Confirmation before destructive actions: a styled <dialog>, or the browser's confirm().
  var dlg = document.getElementById("confirm-dialog");
  var ask = function (text, okLabel, then) {
    if (!dlg || typeof dlg.showModal !== "function") { if (window.confirm(text)) then(); return; }
    dlg.querySelector("[data-text]").textContent = text;
    dlg.querySelector("[data-ok]").textContent = okLabel;
    dlg.returnValue = "";
    dlg.onclose = function () { if (dlg.returnValue === "ok") then(); };
    dlg.showModal();
    dlg.querySelector("[data-ok]").focus();
  };
  $$("form[data-confirm]").forEach(function (f) {
    f.addEventListener("submit", function (ev) {
      if (f.dataset.confirmed) return;
      ev.preventDefault();
      var btn = f.querySelector("button");
      ask(f.getAttribute("data-confirm"), btn ? btn.textContent.trim() : "Confirm", function () {
        var c = document.createElement("input");
        c.type = "hidden"; c.name = "confirm"; c.value = "1";
        f.appendChild(c);
        f.dataset.confirmed = "1";
        f.submit();
      });
    });
  });

  // Slideshow picker: numbering follows ticks; arrows move items (DOM order = submitted order).
  $$("[data-orderable]").forEach(function (list) {
    list.addEventListener("change", function (ev) {
      if (ev.target.type === "checkbox") ev.target.closest("li").classList.toggle("picked", ev.target.checked);
    });
    list.addEventListener("click", function (ev) {
      var b = ev.target.closest("button");
      if (!b) return;
      var li = b.closest("li");
      if (b.hasAttribute("data-up") && li.previousElementSibling) list.insertBefore(li, li.previousElementSibling);
      else if (b.hasAttribute("data-down") && li.nextElementSibling) list.insertBefore(li.nextElementSibling, li);
      else return;
      li.classList.remove("moved"); void li.offsetWidth; li.classList.add("moved");
      b.focus();
    });
  });

  // Reachability hint under website address fields (checked when the address is changed).
  $$("input[data-check-url]").forEach(function (inp) {
    var out = inp.closest("form").querySelector("[data-url-result]");
    var check = function () {
      if (!inp.value) { out.textContent = ""; return; }
      out.textContent = "Checking whether the site can be reached…";
      out.className = "hint";
      fetch("/api/check-url", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ url: inp.value }) })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          out.textContent = j.ok ? "The site can be reached." : j.message + (j.message === "Not reachable right now" ? ". The screen will show the offline copy until it is." : "");
          out.className = "hint " + (j.ok ? "ok-text" : "warn-text");
        })
        .catch(function () { out.textContent = ""; });
    };
    inp.addEventListener("change", check);
  });

  // Weekly schedule: switch label and dimmed times follow the switch.
  $$("[data-day]").forEach(function (row) {
    var cb = row.querySelector("input[type=checkbox]");
    var txt = row.querySelector("[data-switch-text]");
    cb.addEventListener("change", function () {
      row.classList.toggle("closed", !cb.checked);
      txt.textContent = cb.checked ? "On" : "Off";
    });
  });

  // Exception form: own hours only for "on", and the time pickers only when asked for.
  $$("form[data-exception]").forEach(function (f) {
    var type = f.querySelector("[data-type]"), custom = f.querySelector("[data-custom]");
    var hours = f.querySelector("[data-hours]"), pick = f.querySelector("[data-hours-pick]");
    var sync = function () {
      var on = type.value === "on";
      hours.hidden = !on;
      if (!on) custom.checked = false;
      pick.hidden = !(on && custom.checked);
    };
    type.addEventListener("change", sync); custom.addEventListener("change", sync); sync();
  });

  // Offline copy: show only the fields (and the SD-card warning) that belong to the chosen frequency.
  $$("form[data-cache-auto]").forEach(function (f) {
    var sync = function () {
      var picked = f.querySelector("input[name=auto]:checked");
      var mode = picked ? picked.value : "manual";
      $$("[data-auto-for]", f).forEach(function (el) {
        el.hidden = el.getAttribute("data-auto-for").split(" ").indexOf(mode) < 0;
      });
    };
    $$("input[name=auto]", f).forEach(function (r) { r.addEventListener("change", sync); });
    sync();
  });

  // Uploads: drag-and-drop onto the drop area; one file per request with a result per file.
  $$("form[data-upload]").forEach(function (form) {
    var results = document.querySelector("[data-upload-results]");
    var input = form.querySelector("input[type=file]");
    var drop = form.querySelector("[data-drop]");
    var btn = form.querySelector("button");
    var label = drop.querySelector("strong");
    var showCount = function () {
      var n = input.files.length;
      label.textContent = n ? n + (n === 1 ? " image chosen" : " images chosen") : "Drop images here, or choose files";
    };
    input.addEventListener("change", showCount);
    ["dragenter", "dragover"].forEach(function (t) {
      drop.addEventListener(t, function (ev) { ev.preventDefault(); drop.classList.add("over"); });
    });
    ["dragleave", "drop"].forEach(function (t) {
      drop.addEventListener(t, function () { drop.classList.remove("over"); });
    });
    drop.addEventListener("drop", function (ev) {
      ev.preventDefault();
      if (ev.dataTransfer && ev.dataTransfer.files.length) { input.files = ev.dataTransfer.files; showCount(); }
    });
    form.addEventListener("submit", function (ev) {
      var files = input.files;
      if (!files.length || !window.fetch) return;
      ev.preventDefault();
      btn.disabled = true;
      results.textContent = "";
      var i = 0, okCount = 0;
      var nextFile = function () {
        if (i >= files.length) {
          btn.textContent = "Upload";
          if (okCount) setTimeout(function () { location.reload(); }, 1200); else btn.disabled = false;
          return;
        }
        var f = files[i++];
        btn.textContent = "Uploading " + i + " of " + files.length + "…";
        var li = document.createElement("li");
        li.textContent = f.name + ": uploading…";
        results.appendChild(li);
        var fd = new FormData();
        fd.append("files", f);
        fetch(form.action, { method: "POST", body: fd, headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch" } })
          .then(function (r) { return r.ok ? r.json() : { results: [{ ok: false, message: "Upload failed (HTTP " + r.status + ")" }] }; })
          .then(function (j) {
            var r = j.results[0];
            if (r.ok) okCount++;
            li.textContent = (r.ok ? "✓ " : "✗ ") + f.name + ": " + r.message;
            li.className = r.ok ? "ok-text" : "warn-text";
          })
          .catch(function () { li.textContent = "✗ " + f.name + ": upload failed"; li.className = "warn-text"; })
          .then(nextFile);
      };
      nextFile();
    });
  });
})();
