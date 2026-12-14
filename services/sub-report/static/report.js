/* "Báo phụ đề sai" button in Jellyfin's web player, next to CC.
 * Added to index.html by appdata/jellyfin/custom-cont-init.d/60-sub-report.sh. */
(() => {
  "use strict";
  if (window.__subReport) return;
  window.__subReport = true;

  const API = new URL(document.currentScript.src).origin;
  const T = {
    button: "Báo phụ đề sai", ask: "Phụ đề nào bị sai?", playing: "đang xem",
    cancel: "Hủy", send: "Gửi", loading: "Đang tải…", sending: "Đang gửi…",
    thanks: "Cảm ơn! Đã gửi báo cáo.", none: "Phim này không có phụ đề.",
    failed: "Không gửi được, vui lòng thử lại.",
    idle: "Chưa nhận ra phim đang xem. Thử lại sau vài giây.",
  };
  let panel = null;

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  // Phone apps keep the device id in the app, so ask Jellyfin's own client first.
  function auth() {
    const c = window.ApiClient;
    if (c?.accessToken?.() && c.deviceId?.()) return { token: c.accessToken(), device: c.deviceId() };
    const servers = JSON.parse(localStorage.getItem("jellyfin_credentials") || "{}").Servers || [];
    return { token: servers.find((s) => s.AccessToken)?.AccessToken, device: localStorage.getItem("_deviceId2") };
  }

  async function call(path, body) {
    const r = await fetch(API + path, {
      method: "POST",
      headers: { Authorization: `Bearer ${auth().token}`, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!r.ok) throw Object.assign(new Error(path), { status: r.status });
    return r.json();
  }

  // iPhones can swallow the click after a tap when the page changes around it,
  // so act on touchend and cancel the click that would follow.
  function onTap(node, act) {
    let start = null;
    node.addEventListener("touchstart", (e) => {
      const t = e.touches[0];
      start = e.touches.length === 1 ? { x: t.clientX, y: t.clientY } : null;
    }, { passive: true });
    node.addEventListener("touchend", (e) => {
      const t = e.changedTouches[0];
      const tap = start && Math.hypot(t.clientX - start.x, t.clientY - start.y) < 12;
      start = null;
      if (!tap) return;
      e.preventDefault();
      if (!node.disabled) act();
    });
    node.addEventListener("click", (e) => { e.stopPropagation(); act(); });
  }

  function close() {
    panel?.remove();
    panel = null;
  }

  function toast(text) {
    const t = el("div", "sr-toast", text);
    t.setAttribute("role", "status");
    (document.fullscreenElement || document.body).append(t);
    setTimeout(() => t.remove(), 3500);
  }

  async function open() {
    if (panel) return close();
    const mine = panel = el("div", "sr-back");
    const box = el("div", "sr-box");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", T.button);
    box.tabIndex = -1;
    const status = el("p", "sr-note", T.loading);
    box.append(status);
    panel.append(box);
    // Keep taps and keys here: Jellyfin would pause or seek the film on them.
    for (const type of ["click", "dblclick", "mousedown", "mouseup", "pointerdown", "pointerup",
      "touchstart", "touchend", "keydown", "keyup", "keypress", "wheel"]) {
      panel.addEventListener(type, (e) => {
        e.stopPropagation();
        if (type === "click" && e.target === mine) close();
        if (type === "keydown" && e.key === "Escape") close();
      }, { passive: true });
    }
    (document.fullscreenElement || document.body).append(panel);
    box.focus();

    const video = document.querySelector("video.htmlvideoplayer");
    const position = video ? Math.floor(video.currentTime) : null;
    let now;
    try {
      now = await call("/api/now", { device: auth().device });
    } catch (e) {
      status.textContent = e.status === 409 ? T.idle : T.failed;
    }
    if (panel !== mine) return;

    const cancel = el("button", "sr-btn", T.cancel);
    cancel.type = "button";
    onTap(cancel, close);
    const row = el("div", "sr-row");
    row.append(cancel);
    if (!now || !now.tracks.length) {
      if (now) status.textContent = T.none;
      return box.append(row);
    }

    const list = el("div", "sr-list");
    const send = el("button", "sr-btn sr-main", T.send);
    send.type = "button";
    const picked = () => [...list.querySelectorAll("input:checked")].map((i) => i.value);
    const update = () => { send.disabled = !picked().length; };
    // The one on screen first: it is nearly always the one being reported.
    for (const t of [...now.tracks].sort((a, b) => b.playing - a.playing)) {
      const label = el("label", "sr-track");
      const check = el("input");
      check.type = "checkbox";
      check.value = t.key;
      check.checked = t.playing;
      label.append(check, el("span", "", t.label));
      if (t.playing) label.append(el("em", "", T.playing));
      list.append(label);
    }
    list.addEventListener("change", update);
    onTap(send, async () => {
      if (send.disabled) return;
      send.disabled = true;
      send.textContent = T.sending;
      try {
        await call("/api/reports", {
          item_id: now.item_id, source_id: now.source_id, position_s: position, tracks: picked(),
        });
        if (panel === mine) close();
        toast(T.thanks);
      } catch {
        status.textContent = T.failed;
        send.textContent = T.send;
        update();
      }
    });
    update();
    row.append(send);
    status.textContent = T.ask;
    box.replaceChildren(el("h3", "", now.title), status, list, row);
  }

  const button = el("button", "sr-open autoSize paper-icon-button-light");
  button.type = "button";
  button.title = T.button;
  button.setAttribute("aria-label", T.button);
  const icon = el("span", "xlargePaperIconButton material-icons flag");
  icon.setAttribute("aria-hidden", "true");
  button.append(icon);
  onTap(button, open);

  // Jellyfin rebuilds the player bar for every playback, so keep looking.
  function ensure() {
    const cc = [...document.querySelectorAll(".videoOsdBottom .btnSubtitles")]
      .find((n) => !n.closest(".page.hide"));
    if (!cc) return close();
    // After CC: Vocabox keeps its own button directly before it.
    if (cc.nextElementSibling !== button) cc.after(button);
    button.classList.toggle("hide", cc.classList.contains("hide"));
  }

  const style = el("style");
  style.textContent = `
    .sr-back { position: fixed; inset: 0; z-index: 99999; display: flex; align-items: center;
      justify-content: center; padding: 16px; background: rgba(0,0,0,.55); }
    .sr-box { box-sizing: border-box; width: 100%; max-width: 380px; max-height: 100%; overflow: auto;
      padding: 20px; border-radius: 12px; background: #202124; color: #eee; outline: 0;
      font: 16px/1.4 system-ui, sans-serif; }
    .sr-box h3 { margin: 0 0 4px; font-size: 18px; }
    .sr-note { margin: 0 0 12px; color: #b8bcc2; }
    .sr-track { display: flex; align-items: center; gap: 12px; min-height: 44px; cursor: pointer; }
    .sr-track input { width: 20px; height: 20px; margin: 0; flex: none; accent-color: #00a4dc; }
    .sr-track span { overflow-wrap: anywhere; }
    .sr-track em { margin-left: auto; flex: none; color: #4cc3ee; font-style: normal; font-size: 13px; }
    .sr-row { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }
    .sr-btn { min-height: 44px; padding: 0 18px; border: 0; border-radius: 8px; background: #3a3c40;
      color: #fff; font: inherit; cursor: pointer; }
    .sr-main { background: #007ea8; }
    .sr-btn:disabled { opacity: .45; cursor: default; }
    .sr-btn:focus-visible, .sr-track input:focus-visible { outline: 2px solid #fff; outline-offset: 2px; }
    .sr-toast { position: fixed; z-index: 99999; left: 50%; top: 12%; transform: translateX(-50%);
      padding: 12px 18px; border-radius: 8px; background: #202124; color: #fff;
      font: 16px system-ui, sans-serif; }
  `;
  document.head.append(style);
  ensure();
  setInterval(ensure, 1000);
})();
