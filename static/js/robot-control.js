// QORGAU 360: manual control of a robot through its bridge.
// Safety model: movement is sent only while a button or key is held, and repeated
// several times a second; the server forgets it after ROBOT_TELEOP_TTL_MS and the
// bridge stops the robot. Emergency stop is always available.
"use strict";

(() => {
  const root = document.querySelector("[data-robot-control]");
  if (!root) return;

  const $ = (sel) => root.querySelector(sel);
  const $$ = (sel) => Array.from(root.querySelectorAll(sel));
  const csrf = root.querySelector("input[name=csrfmiddlewaretoken]").value;
  const maxSpeed = Number(root.dataset.maxSpeed) || 0.5;
  const DRIVE_HZ = 5;
  const HEARTBEAT_MS = 2000;
  const STATUS_MS = 1000;

  let mine = false; // this page holds the control session
  let blocked = "";
  const held = new Set(); // active movement keys
  let frameAge = null; // seconds since the latest camera frame, from the status poll

  async function post(url, data) {
    try {
      const response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
        body: JSON.stringify(data || {}),
        credentials: "same-origin",
      });
      const body = await response.json().catch(() => ({}));
      return { ok: response.ok && body.ok !== false, body, status: response.status };
    } catch (error) {
      return { ok: false, body: { error: String(error) }, status: 0 };
    }
  }

  // --- Movement ---------------------------------------------------------------
  const speed = $("[data-speed]");
  const speedLabel = $("[data-speed-label]");
  const fraction = () => Number(speed.value) / 100;
  const renderSpeed = () => {
    speedLabel.textContent = `${(maxSpeed * fraction()).toFixed(2)} м/с`;
  };
  speed.addEventListener("input", renderSpeed);
  renderSpeed();

  function velocity() {
    const v = maxSpeed * fraction();
    let vx = 0, vy = 0, vyaw = 0;
    if (held.has("forward")) vx += v;
    if (held.has("back")) vx -= v;
    if (held.has("left")) vy += v;
    if (held.has("right")) vy -= v;
    if (held.has("turn-left")) vyaw += 0.8 * fraction() + 0.2;
    if (held.has("turn-right")) vyaw -= 0.8 * fraction() + 0.2;
    return { vx, vy, vyaw };
  }

  let lastDrive = 0;
  async function sendDrive(force) {
    if (!mine) return;
    const now = Date.now();
    if (!force && now - lastDrive < 1000 / DRIVE_HZ - 20) return;
    lastDrive = now;
    const result = await post(root.dataset.driveUrl, velocity());
    if (!result.ok && result.status === 409) {
      held.clear();
      renderPad();
      refreshStatus();
    }
  }
  // While moving: DRIVE_HZ; while idle: a zero command every few seconds keeps the session.
  setInterval(() => { if (held.size) sendDrive(false); }, 1000 / DRIVE_HZ);
  setInterval(() => { if (mine && !held.size) sendDrive(true); }, HEARTBEAT_MS);

  function renderPad() {
    $$("[data-move]").forEach((b) => {
      b.classList.toggle("is-held", held.has(b.dataset.move));
      b.disabled = !mine || Boolean(blocked);
    });
    $$("[data-command]").forEach((b) => { b.disabled = !mine || Boolean(blocked); });
  }

  function press(move) {
    if (!mine || blocked) return;
    if (move === "stop") { held.clear(); renderPad(); sendDrive(true); return; }
    if (held.has(move)) return;
    held.add(move);
    renderPad();
    sendDrive(true);
  }
  function release(move) {
    if (!held.delete(move)) return;
    renderPad();
    sendDrive(true); // send the new (possibly zero) velocity at once
  }
  function releaseAll() {
    if (!held.size) return;
    held.clear();
    renderPad();
    sendDrive(true);
  }

  $$("[data-move]").forEach((button) => {
    const move = button.dataset.move;
    button.addEventListener("pointerdown", (e) => { e.preventDefault(); button.setPointerCapture(e.pointerId); press(move); });
    button.addEventListener("pointerup", () => release(move));
    button.addEventListener("pointercancel", () => release(move));
    button.addEventListener("lostpointercapture", () => release(move));
    button.addEventListener("contextmenu", (e) => e.preventDefault());
  });

  const KEYS = { KeyW: "forward", KeyS: "back", KeyA: "left", KeyD: "right", KeyQ: "turn-left", KeyE: "turn-right",
                 ArrowUp: "forward", ArrowDown: "back", ArrowLeft: "turn-left", ArrowRight: "turn-right" };
  const typing = (e) => e.target.closest("input, textarea, select, [contenteditable]") && e.target.type !== "range";
  document.addEventListener("keydown", (e) => {
    if (typing(e) || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.code === "Space") { e.preventDefault(); if (!e.repeat) estop(); return; }
    const move = KEYS[e.code];
    if (move) { e.preventDefault(); press(move); }
  });
  document.addEventListener("keyup", (e) => {
    const move = KEYS[e.code];
    if (move) release(move);
  });
  // Leaving the tab or window must never leave the robot walking.
  window.addEventListener("blur", releaseAll);
  document.addEventListener("visibilitychange", () => { if (document.hidden) releaseAll(); });
  window.addEventListener("pagehide", () => {
    if (!mine) return;
    const form = new FormData();
    form.append("csrfmiddlewaretoken", csrf);
    navigator.sendBeacon?.(root.dataset.releaseUrl, form);
  });

  // --- Commands -----------------------------------------------------------------
  const banner = $("[data-estop-banner]");
  async function estop() {
    held.clear();
    renderPad();
    banner.hidden = false;
    setTimeout(() => { banner.hidden = true; }, 4000);
    await post(root.dataset.commandUrl, { kind: "estop" });
    refreshStatus();
  }
  $("[data-estop]").addEventListener("click", estop);

  $$("[data-command]").forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      const result = await post(root.dataset.commandUrl, { kind: button.dataset.command, clip: button.dataset.clip || "" });
      if (!result.ok) showError(result.body.error);
      button.disabled = false;
      refreshStatus();
    });
  });

  // --- Session --------------------------------------------------------------------
  $("[data-take]").addEventListener("click", async () => {
    let result = await post(root.dataset.takeUrl, {});
    if (!result.ok && result.status === 409 && /управляет/i.test(result.body.error || "")) {
      if (window.confirm(root.dataset.msgTakenConfirm)) result = await post(root.dataset.takeUrl, { force: true });
    }
    if (!result.ok) showError(result.body.error);
    refreshStatus();
  });
  $("[data-release]").addEventListener("click", async () => {
    held.clear();
    await post(root.dataset.releaseUrl, {});
    refreshStatus();
  });

  const blockBox = $("[data-block-reason]");
  let errorTimer = null;
  function showError(message) {
    if (!message) return;
    blockBox.textContent = message;
    blockBox.hidden = false;
    clearTimeout(errorTimer);
    errorTimer = setTimeout(() => renderBlock(), 5000);
  }
  function renderBlock() {
    blockBox.textContent = blocked;
    blockBox.hidden = !blocked;
  }

  // --- Status ---------------------------------------------------------------------
  const yesNo = (ok, yes, no) => `<span class="${ok ? "text-safe-700" : "text-alert-700"}">${ok ? yes : no}</span>`;
  const escapeHtml = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const STATE_CLASS = { done: "text-safe-700", error: "text-alert-700", sent: "text-brand", queued: "text-slate-500" };
  const STATE_LABEL = { done: "выполнено", error: "ошибка", sent: "отправлено", queued: "в очереди" };

  async function refreshStatus() {
    let data;
    try {
      const response = await fetch(root.dataset.statusUrl, { credentials: "same-origin", headers: { Accept: "application/json" } });
      if (response.redirected || !response.ok) return;
      data = await response.json();
    } catch {
      return;
    }
    const wasMine = mine;
    mine = Boolean(data.session && data.session.mine);
    blocked = data.block_reason || "";
    if (wasMine && !mine) held.clear();

    $("[data-st-online]").innerHTML = yesNo(data.online, "на связи", "нет связи");
    $("[data-st-link]").innerHTML = yesNo(data.link_ok && data.online, "подключён", "не подключён");
    $("[data-st-battery]").textContent = data.online ? `${data.battery}%` : "—";
    $("[data-st-operator]").textContent = data.session ? (data.session.mine ? "вы" : data.session.operator) : "никто";
    $("[data-st-bridge]").textContent = data.bridge ? `Мост: ${data.bridge}` : "";
    $("[data-st-error]").textContent = data.error || "";
    frameAge = data.frame_age;
    renderFrameAge();

    $("[data-take]").hidden = mine;
    $("[data-take]").disabled = Boolean(blocked);
    $("[data-release]").hidden = !mine;
    if (!errorTimer || blockBox.hidden) renderBlock();
    renderPad();

    const log = $("[data-command-log]");
    if (data.commands.length) {
      log.innerHTML = data.commands.map((c) => `<li class="flex items-center gap-2 px-4 py-2">
        <span class="text-xs tabular-nums text-slate-500">${escapeHtml(c.at)}</span>
        <span class="min-w-0 flex-1 truncate">${escapeHtml(c.kind)}${c.clip ? `: ${escapeHtml(c.clip)}` : ""}</span>
        <span class="text-xs ${STATE_CLASS[c.state] || ""}" title="${escapeHtml(c.error)}">${STATE_LABEL[c.state] || ""}</span></li>`).join("");
    }
  }
  setInterval(refreshStatus, STATUS_MS);
  refreshStatus();

  // --- Camera ---------------------------------------------------------------------
  // The latest frame is reloaded as soon as the previous one has loaded. Its age comes
  // with the status poll; frames are never stored on the server.
  const img = $("[data-robot-frame]");
  const placeholder = $("[data-frame-placeholder]");
  const ageLabel = $("[data-frame-age]");
  function renderFrameAge() {
    const stale = frameAge !== null && frameAge > 3;
    img.classList.toggle("is-stale", stale);
    ageLabel.textContent = stale ? `${root.dataset.msgStale}: ${Math.round(frameAge)} с` : "";
    if (frameAge === null) {
      img.hidden = true;
      placeholder.hidden = false;
      placeholder.textContent = root.dataset.msgNoFrame;
    }
  }
  function nextFrame(delay) {
    setTimeout(() => {
      if (root.dataset.hasCamera !== "1" || document.hidden || frameAge === null) { nextFrame(1000); return; }
      img.src = `${root.dataset.frameUrl}?t=${Date.now()}`;
    }, delay);
  }
  img.addEventListener("load", () => {
    img.hidden = false;
    placeholder.hidden = true;
    nextFrame(150);
  });
  img.addEventListener("error", () => nextFrame(1000)); // 204 (no frame yet) or a network hiccup
  if (root.dataset.hasCamera === "1") nextFrame(0);
})();
