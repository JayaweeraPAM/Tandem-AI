/* Tandem base kit behaviour: mobile nav, scroll reveal, filter chips, form validation, theme toggle.
   Everything is opt-in through classes / data attributes, so the page's own script.js stays small. */
(function () {
  "use strict";
  var doc = document.documentElement;
  doc.classList.remove("no-js");

  // theme: html[data-theme] is the only switch; the colours live in the design tokens
  try { var saved = localStorage.getItem("theme"); if (saved) doc.dataset.theme = saved; } catch (e) {}
  document.querySelectorAll("[data-theme-toggle]").forEach(function (b) {
    b.addEventListener("click", function () {
      var dark = (doc.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
      doc.dataset.theme = dark ? "light" : "dark";
      try { localStorage.setItem("theme", doc.dataset.theme); } catch (e) {}
      b.setAttribute("aria-pressed", String(!dark));
    });
  });

  // mobile navigation
  var toggle = document.querySelector(".nav-toggle");
  var nav = toggle && document.getElementById(toggle.getAttribute("aria-controls") || "site-nav");
  if (toggle && nav) {
    var setOpen = function (open) {
      toggle.setAttribute("aria-expanded", String(open));
      nav.classList.toggle("is-open", open);
    };
    toggle.addEventListener("click", function () { setOpen(toggle.getAttribute("aria-expanded") !== "true"); });
    nav.addEventListener("click", function (e) { if (e.target.closest("a")) setOpen(false); });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && toggle.getAttribute("aria-expanded") === "true") { setOpen(false); toggle.focus(); }
    });
  }

  // current section in the nav
  var links = Array.prototype.slice.call(document.querySelectorAll('.site-nav a[href^="#"]:not(.btn)'));
  if ("IntersectionObserver" in window && links.length) {
    var byId = {};
    links.forEach(function (a) { byId[a.getAttribute("href").slice(1)] = a; });
    var spy = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting && byId[en.target.id]) {
          links.forEach(function (a) { a.removeAttribute("aria-current"); });
          byId[en.target.id].setAttribute("aria-current", "true");
        }
      });
    }, { rootMargin: "-45% 0px -50% 0px" });
    Object.keys(byId).forEach(function (id) { var s = document.getElementById(id); if (s) spy.observe(s); });
  }

  // reveal on scroll
  var reveals = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) { en.target.classList.add("is-visible"); io.unobserve(en.target); }
      });
    }, { threshold: 0.12, rootMargin: "0px 0px -40px 0px" });
    reveals.forEach(function (el, i) { el.style.transitionDelay = Math.min(i % 4, 3) * 80 + "ms"; io.observe(el); });
  } else {
    reveals.forEach(function (el) { el.classList.add("is-visible"); });
  }

  // filter chips: <div class="chips" data-filter-target="#menu-grid"><button class="chip" data-filter="all">
  document.querySelectorAll(".chips").forEach(function (group) {
    var target = document.querySelector(group.getAttribute("data-filter-target") || ".card-grid");
    if (!target) return;
    var chips = group.querySelectorAll("[data-filter]");
    chips.forEach(function (chip) {
      chip.setAttribute("aria-pressed", String(chip.getAttribute("data-filter") === "all"));
      chip.addEventListener("click", function () {
        var f = chip.getAttribute("data-filter");
        chips.forEach(function (c) { c.setAttribute("aria-pressed", String(c === chip)); });
        Array.prototype.forEach.call(target.children, function (item) {
          var cats = (item.getAttribute("data-category") || "").split(/\s+/);
          item.hidden = !(f === "all" || cats.indexOf(f) !== -1);
        });
      });
    });
  });

  // forms: <form data-validate novalidate>, a .field-error under each control, a .form-success[hidden]
  var EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
  document.querySelectorAll("form[data-validate]").forEach(function (form) {
    var message = function (el) {
      if (el.validity.valueMissing) return (el.dataset.label || "This field") + " is required.";
      if (el.type === "email" && el.value && !EMAIL.test(el.value)) return "Enter a valid email address.";
      if (el.validity.tooShort) return "Please write at least " + el.minLength + " characters.";
      return "";
    };
    var check = function (el) {
      var field = el.closest(".field");
      var out = field && field.querySelector(".field-error");
      var msg = message(el);
      if (field) field.classList.toggle("has-error", !!msg);
      el.setAttribute("aria-invalid", String(!!msg));
      if (out) { out.textContent = msg; if (!out.id) out.id = (el.id || el.name) + "-error"; el.setAttribute("aria-describedby", out.id); }
      return !msg;
    };
    var controls = form.querySelectorAll("input, textarea, select");
    controls.forEach(function (el) {
      el.addEventListener("blur", function () { if (el.value) check(el); });
      el.addEventListener("input", function () { if (el.getAttribute("aria-invalid") === "true") check(el); });
    });
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var firstBad = null;
      controls.forEach(function (el) { if (!check(el) && !firstBad) firstBad = el; });
      var ok = form.querySelector(".form-success");
      if (firstBad) { firstBad.focus(); if (ok) ok.hidden = true; return; }
      form.reset();
      if (ok) { ok.hidden = false; ok.setAttribute("role", "status"); ok.focus && ok.setAttribute("tabindex", "-1"); }
    });
  });

  // footer year
  document.querySelectorAll("[data-year]").forEach(function (el) { el.textContent = new Date().getFullYear(); });
})();
