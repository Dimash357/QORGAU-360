// QORGAU 360 — small progressive enhancements. Every page works without this file.
(function () {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  // Toasts: dismiss on click, fade out automatically.
  function initToasts(root) {
    $$("[data-toast]", root).forEach((toast) => {
      const close = () => toast.remove();
      $("[data-dismiss]", toast)?.addEventListener("click", close);
      setTimeout(close, 7000);
    });
  }

  // Confirmation for irreversible actions and one-shot submit protection.
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
      event.preventDefault();
      return;
    }
    if (form.matches("[data-busy-form], [data-report-form]")) {
      if (form.dataset.submitted) {
        event.preventDefault();
        return;
      }
      form.dataset.submitted = "1";
      const button = event.submitter || $("button[type=submit], button:not([type])", form);
      if (button) {
        button.setAttribute("aria-busy", "true");
        // Keep the clicked button's name/value in the submission.
        if (button.name) {
          const hidden = document.createElement("input");
          hidden.type = "hidden";
          hidden.name = button.name;
          hidden.value = button.value;
          form.appendChild(hidden);
        }
        setTimeout(() => { button.disabled = true; }, 0);
      }
    }
  });

  // Reporter form: location override and submit label.
  function initReportForm() {
    const form = $("[data-report-form]");
    if (!form) return;
    const toggle = $("[data-toggle-location]", form);
    const fields = $("#location-fields", form);
    toggle?.addEventListener("click", () => {
      const open = fields.hidden;
      fields.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
      if (open) $("select", fields)?.focus();
    });

    const label = $("[data-submit-label]", form);
    const defaultLabel = label?.textContent;
    const update = () => {
      const checked = $("input[name=category]:checked", form);
      if (!label) return;
      const title = checked ? $(`label[for="${checked.id}"] [data-cat-label]`, form)?.textContent : "";
      label.textContent = checked && title ? `${defaultLabel}: ${title.trim().toLowerCase()}` : defaultLabel;
    };
    form.addEventListener("change", update);
    update();
  }

  // Copy tracking link.
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy]");
    if (!button) return;
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      const span = $("span", button);
      const original = span.textContent;
      span.textContent = button.dataset.copiedLabel || original;
      setTimeout(() => { span.textContent = original; }, 2000);
    } catch (_) {
      window.prompt("", button.dataset.copy);
    }
  });

  // Dispatcher dashboard.
  function initDashboard() {
    const filters = $("#filters");
    if (!filters) return;

    document.addEventListener("click", (event) => {
      const tab = event.target.closest("[data-floor-tab]");
      if (tab) {
        $("[data-floor-input]", filters).value = tab.dataset.floorTab;
        window.htmx?.trigger(filters, "change");
      }
      if (event.target.closest("[data-clear-card]")) $("#map-card").replaceChildren();
      if (event.target.closest("[data-dismiss-alert]")) $("[data-new-alert]").hidden = true;
    });

    // Map pins are SVG groups: let Enter/Space open them like buttons.
    document.addEventListener("keydown", (event) => {
      const pin = event.target.closest?.(".pin[role=button]");
      if (pin && (event.key === "Enter" || event.key === " ")) {
        event.preventDefault();
        pin.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      }
    });

    // Sound signal (browsers allow audio only after a user gesture).
    let soundOn = localStorage.getItem("qorgau-sound") === "on";
    let audio;
    const soundButton = $("[data-sound-toggle]");
    const renderSound = () => {
      soundButton.setAttribute("aria-pressed", String(soundOn));
      $("[data-sound-on]", soundButton).hidden = !soundOn;
      $("[data-sound-off]", soundButton).hidden = soundOn;
    };
    soundButton?.addEventListener("click", () => {
      soundOn = !soundOn;
      localStorage.setItem("qorgau-sound", soundOn ? "on" : "off");
      renderSound();
      if (soundOn) beep();
    });
    if (soundButton) renderSound();

    function beep() {
      try {
        audio = audio || new (window.AudioContext || window.webkitAudioContext)();
        [0, 0.25].forEach((offset) => {
          const osc = audio.createOscillator();
          const gain = audio.createGain();
          osc.frequency.value = 880;
          gain.gain.setValueAtTime(0.15, audio.currentTime + offset);
          gain.gain.exponentialRampToValueAtTime(0.001, audio.currentTime + offset + 0.2);
          osc.connect(gain).connect(audio.destination);
          osc.start(audio.currentTime + offset);
          osc.stop(audio.currentTime + offset + 0.2);
        });
      } catch (_) { /* audio unavailable */ }
    }

    const baseTitle = document.title;
    let lastNewest = Number($("#counters")?.dataset.newestNew || 0);
    let lastSilent = Number($("#counters")?.dataset.policeSilent || 0);
    const renderTitle = () => {
      const count = Number($("#counters")?.dataset.newCount || 0);
      document.title = count ? `(${count}) ${baseTitle}` : baseTitle;
    };
    renderTitle();

    // Connection state of the live feed.
    const okBadge = $("[data-connection-ok]");
    const lostBadge = $("[data-connection-lost]");
    const setConnection = (ok) => {
      if (okBadge) okBadge.hidden = !ok;
      if (lostBadge) lostBadge.hidden = ok;
    };
    document.body.addEventListener("htmx:afterRequest", (event) => {
      const xhr = event.detail.xhr;
      // Session expired: the request was redirected to the login page.
      if (xhr && xhr.responseURL && xhr.responseURL.includes("/accounts/login/")) {
        window.location.reload();
        return;
      }
      setConnection(event.detail.successful);
    });
    document.body.addEventListener("htmx:sendError", () => setConnection(false));

    document.body.addEventListener("htmx:afterSettle", () => {
      const counters = $("#counters");
      if (!counters) return;
      renderTitle();
      const newest = Number(counters.dataset.newestNew || 0);
      if (newest > lastNewest) {
        const alertBox = $("[data-new-alert]");
        $("[data-new-alert-text]", alertBox).textContent = counters.dataset.newestLabel || "";
        alertBox.hidden = false;
        if (soundOn) beep();
      }
      lastNewest = Math.max(lastNewest, newest);
      const silent = Number(counters.dataset.policeSilent || 0);
      if (silent > lastSilent && soundOn) beep();
      lastSilent = silent;
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    initToasts(document);
    initReportForm();
    initDashboard();
  });
})();
