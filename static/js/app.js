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

  // Floor map: zoom, pan, room search and layers. The map is redrawn by live
  // updates every few seconds, so the view state is kept here and re-applied.
  const mapViews = {};
  const hiddenLayers = new Set(JSON.parse(localStorage.getItem("qorgau-map-hidden") || "[]"));
  let pendingZone = null;
  const foundZones = {}; // floor -> zone found by search, kept across live redraws

  function initMaps(root) {
    $$("[data-map]", root).forEach((map) => {
      if (map.dataset.ready) return;
      map.dataset.ready = "1";
      const svg = $("svg", map);
      const tools = $("[data-map-tools]", map);
      if (!svg || !tools) return;
      tools.hidden = false;
      const key = map.dataset.floor;
      const vb = svg.viewBox.baseVal;
      const full = { x: vb.x, y: vb.y, w: vb.width, h: vb.height };
      let view = mapViews[key] || { ...full };

      const clamp = (v) => {
        const w = Math.min(full.w, Math.max(full.w / 8, v.w));
        const h = w * (full.h / full.w);
        const x = Math.min(full.x + full.w - w, Math.max(full.x, v.x));
        const y = Math.min(full.y + full.h - h, Math.max(full.y, v.y));
        return { x, y, w, h };
      };
      const apply = (v) => {
        view = clamp(v);
        mapViews[key] = view;
        svg.setAttribute("viewBox", `${view.x} ${view.y} ${view.w} ${view.h}`);
        map.toggleAttribute("data-zoomed", view.w < full.w - 0.5);
      };
      const zoomAt = (factor, cx, cy) => {
        cx = cx ?? view.x + view.w / 2;
        cy = cy ?? view.y + view.h / 2;
        const w = view.w * factor;
        const h = w * (full.h / full.w);
        apply({ x: cx - ((cx - view.x) / view.w) * w, y: cy - ((cy - view.y) / view.h) * h, w, h });
      };
      const focusZone = (zoneId) => {
        const zone = $(`[data-zone="${zoneId}"]`, svg);
        if (!zone) return false;
        $$(".zone-found", svg).forEach((z) => z.classList.toggle("zone-found", false));
        zone.classList.add("zone-found");
        foundZones[key] = zoneId;
        const cx = Number(zone.dataset.cx);
        const cy = Number(zone.dataset.cy);
        const w = full.w / 2.2;
        const h = w * (full.h / full.w);
        apply({ x: cx - w / 2, y: cy - h / 2, w, h });
        return true;
      };
      apply(view);
      if (foundZones[key]) $(`[data-zone="${foundZones[key]}"]`, svg)?.classList.add("zone-found", "zone-found-kept");

      // Layers.
      $$("[data-map-layer]", tools).forEach((box) => {
        const layer = box.dataset.mapLayer;
        box.checked = !hiddenLayers.has(layer);
        map.classList.toggle(`hide-${layer}`, !box.checked);
        box.addEventListener("change", () => {
          if (box.checked) hiddenLayers.delete(layer); else hiddenLayers.add(layer);
          localStorage.setItem("qorgau-map-hidden", JSON.stringify([...hiddenLayers]));
          map.classList.toggle(`hide-${layer}`, !box.checked);
        });
      });

      // Zoom buttons and trackpad pinch / Ctrl+wheel.
      tools.addEventListener("click", (event) => {
        const button = event.target.closest("[data-map-zoom]");
        if (!button) return;
        const action = button.dataset.mapZoom;
        if (action === "reset") apply({ ...full });
        else zoomAt(action === "in" ? 0.7 : 1 / 0.7);
      });
      const toPlan = (clientX, clientY) => {
        const point = svg.createSVGPoint();
        point.x = clientX;
        point.y = clientY;
        return point.matrixTransform(svg.getScreenCTM().inverse());
      };
      svg.addEventListener("wheel", (event) => {
        if (!event.ctrlKey && !event.metaKey) return;
        event.preventDefault();
        const p = toPlan(event.clientX, event.clientY);
        zoomAt(event.deltaY < 0 ? 0.85 : 1 / 0.85, p.x, p.y);
      }, { passive: false });

      // Drag to pan when zoomed in. A drag never counts as a click on a pin.
      let drag = null;
      let suppressClick = false;
      svg.addEventListener("pointerdown", (event) => {
        if (!map.hasAttribute("data-zoomed") || event.button !== 0) return;
        drag = { x: event.clientX, y: event.clientY, view: { ...view }, moved: false, id: event.pointerId };
      });
      svg.addEventListener("pointermove", (event) => {
        if (!drag) return;
        const dx = event.clientX - drag.x;
        const dy = event.clientY - drag.y;
        if (!drag.moved && Math.hypot(dx, dy) < 5) return;
        if (!drag.moved) {
          drag.moved = true;
          svg.setPointerCapture(drag.id);
          map.setAttribute("data-panning", "");
        }
        const scale = Math.max(drag.view.w / svg.clientWidth, drag.view.h / svg.clientHeight);
        apply({ ...drag.view, x: drag.view.x - dx * scale, y: drag.view.y - dy * scale });
      });
      const endDrag = () => {
        if (drag?.moved) suppressClick = true;
        drag = null;
        map.removeAttribute("data-panning");
      };
      svg.addEventListener("pointerup", endDrag);
      svg.addEventListener("pointercancel", endDrag);
      svg.addEventListener("click", (event) => {
        if (suppressClick) {
          suppressClick = false;
          event.preventDefault();
          event.stopImmediatePropagation();
        }
      }, true);

      // Room search across all floors of the building.
      const form = $("[data-map-search-form]", tools);
      if (form) {
        const input = $("[data-map-search]", form);
        const message = $("[data-map-search-msg]", form);
        const options = $$("option", form);
        const find = () => {
          const query = input.value.trim().toLowerCase();
          if (!query) return null;
          return options.find((o) => o.value.toLowerCase() === query)
            || options.find((o) => o.value.toLowerCase().includes(query));
        };
        const search = () => {
          const option = find();
          message.textContent = "";
          if (!option) {
            if (input.value.trim()) message.textContent = form.dataset.notFound || "";
            return;
          }
          if (option.dataset.floorId === key) {
            focusZone(option.dataset.zoneId);
          } else {
            pendingZone = option.dataset.zoneId;
            const tab = $(`[data-floor-tab="${option.dataset.floorId}"]`);
            if (tab) tab.click();
          }
        };
        form.addEventListener("submit", (event) => { event.preventDefault(); search(); });
        input.addEventListener("change", search);
      }
      if (pendingZone && focusZone(pendingZone)) pendingZone = null;
    });
  }

  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-print]")) window.print();
  });

  // Emergency activation: the password box is needed only for a real (not drill) event.
  function initEmergencyForm() {
    const form = $("[data-emergency-form]");
    if (!form) return;
    const drill = $("[data-drill-toggle]", form);
    const real = $("[data-real-confirm]", form);
    const update = () => {
      real.hidden = drill.checked;
      $("input", real).required = !drill.checked;
    };
    drill.addEventListener("change", update);
    update();
  }

  let lastMapMarkup = null;
  document.addEventListener("DOMContentLoaded", () => {
    // Remember the map as the server sent it, before scripts change it.
    const mapArea = document.getElementById("map-area");
    if (mapArea) lastMapMarkup = mapArea.innerHTML;
    initEmergencyForm();
    initToasts(document);
    initReportForm();
    initDashboard();
    initMaps(document);
  });
  document.addEventListener("htmx:afterSettle", () => initMaps(document));

  // Live polling re-sends the map every few seconds. Skip the swap when the
  // server markup has not changed, so the plan does not jump or restart its
  // animations; when it has changed, restore zoom and tools right after the
  // swap, before the browser paints, instead of after the settle delay.
  document.addEventListener("htmx:oobBeforeSwap", (event) => {
    const fragment = event.detail.fragment;
    const incoming = fragment && (fragment.id === "map-area" ? fragment : fragment.querySelector?.("#map-area"));
    if (!incoming && event.detail.target?.id !== "map-area") return;
    const markup = (incoming || fragment).innerHTML;
    if (lastMapMarkup === null) {
      lastMapMarkup = markup;
    } else if (markup === lastMapMarkup) {
      event.detail.shouldSwap = false;
      return;
    }
    lastMapMarkup = markup;
  });
  document.addEventListener("htmx:oobAfterSwap", () => initMaps(document));
  document.addEventListener("htmx:afterSwap", () => initMaps(document));

  // Installable app + offline page. Needs HTTPS (or localhost); silently skipped otherwise.
  if ("serviceWorker" in navigator && window.isSecureContext) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
    });
  }
})();
