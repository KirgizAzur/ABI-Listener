(() => {
  "use strict";

  const boot = window.__ABI_BOOT__ || {};
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);

  const els = {
    modeChip: $("#modeChip"),
    settingsBtn: $("#settingsBtn"),
    sourceTabs: $("#sourceTabs"),
    tabLocal: $("#tabLocal"),
    tabBrowser: $("#tabBrowser"),
    localPane: $("#localPane"),
    browserPane: $("#browserPane"),
    processSelect: $("#processSelect"),
    refreshProcesses: $("#refreshProcesses"),
    localStartBtn: $("#localStartBtn"),
    localStopBtn: $("#localStopBtn"),
    localHint: $("#localHint"),
    browserStartBtn: $("#browserStartBtn"),
    browserStopBtn: $("#browserStopBtn"),
    browserHint: $("#browserHint"),
    liveBadge: $("#liveBadge"),
    liveMeta: $("#liveMeta"),
    verdict: $("#verdict"),
    spectrum: $("#spectrum"),
    levelText: $("#levelText"),
    meterInfo: $("#meterInfo"),
    history: $("#history"),
    clearHistory: $("#clearHistory"),
    catalogList: $("#catalogList"),
    catalogCount: $("#catalogCount"),
    catalogSearch: $("#catalogSearch"),
    dropzone: $("#dropzone"),
    fileInput: $("#fileInput"),
    uploadResult: $("#uploadResult"),
    itemsModal: $("#itemsModal"),
    itemsClose: $("#itemsClose"),
    modalId: $("#modalId"),
    modalTitle: $("#modalTitle"),
    modalSub: $("#modalSub"),
    modalPreview: $("#modalPreview"),
    modalItems: $("#modalItems"),
    settingsModal: $("#settingsModal"),
    settingsClose: $("#settingsClose"),
    sensitivityOptions: $("#sensitivityOptions"),
    volumeSlider: $("#volumeSlider"),
    volumeLabel: $("#volumeLabel"),
    diag: $("#diag"),
    toasts: $("#toasts"),
    privacyNote: $("#privacyNote"),
    versionText: $("#versionText"),
  };

  const state = {
    catalog: null,
    byId: new Map(),
    mode: boot.local ? "local" : "browser",
    sensitivity: localStorage.getItem("abi.sensitivity") || boot.defaultSensitivity || "balanced",
    volume: Number(localStorage.getItem("abi.volume") || 0.7),
    localRunning: false,
    localPoll: null,
    localSince: 0,
    localStatus: null,
    localProcesses: [],
    browser: {
      running: false,
      ctx: null,
      stream: null,
      processor: null,
      source: null,
      analyser: null,
      gain: null,
      chunks: 0,
      buffer: [],
      bufferLen: 0,
      totalSamples: 0,
      sampleRate: 48000,
      lastSend: 0,
      sending: false,
      startedAt: 0,
    },
    tracker: null,
    history: [],
    lastSoundId: null,
    lastDet: null,
    preview: null,
    spectrum: new Array(32).fill(0.015),
    shownSpectrum: new Array(32).fill(0.015),
    levelDb: -120,
    health: null,
    errors: new Set(),
  };

  // ------------------------------------------------------------------ helpers
  function toast(message, type = "info", ttl = 4400) {
    const div = document.createElement("div");
    div.className = "toast " + type;
    div.textContent = message;
    els.toasts.appendChild(div);
    while (els.toasts.children.length > 3) els.toasts.firstChild.remove();
    setTimeout(() => div.remove(), ttl);
  }

  async function api(path, options = {}) {
    const resp = await fetch(path, options);
    let data = null;
    try {
      data = await resp.json();
    } catch {
      data = null;
    }
    if (!resp.ok) {
      const msg = (data && (data.error || data.message)) || `HTTP ${resp.status}`;
      throw new Error(msg);
    }
    if (!data) throw new Error("Сервер вернул пустой ответ");
    return data;
  }

  function formatDb(db) {
    if (!Number.isFinite(db) || db < -100) return "-∞ dB";
    return `${db.toFixed(0)} dB`;
  }

  function timeString(ts = Date.now()) {
    const d = new Date(ts);
    return d.toLocaleTimeString("ru-RU", { hour12: false });
  }

  function plural(n, one, few, many) {
    const a = Math.abs(n) % 100;
    const b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b === 1) return one;
    if (b >= 2 && b <= 4) return few;
    return many;
  }

  function setBadge(text, cls = "") {
    els.liveBadge.textContent = text;
    els.liveBadge.className = "badge" + (cls ? " " + cls : "");
  }

  function setModeChip() {
    const el = els.modeChip;
    el.className = "chip";
    if (state.mode === "local") {
      if (!boot.local) {
        el.textContent = "СЕРВЕР";
        el.classList.add("bad");
      } else if (state.localRunning) {
        el.textContent = "ТОЛЬКО ИГРА";
        el.classList.add("good");
      } else {
        el.textContent = "ЛОКАЛЬНО";
        el.classList.add("warn");
      }
    } else {
      el.textContent = state.browser.running ? "СИСТЕМА" : "БРАУЗЕР";
      if (state.browser.running) el.classList.add("warn");
    }
    els.privacyNote.textContent = state.mode === "local" && boot.local
      ? "Локальный режим: звук не покидает компьютер"
      : "Браузерный режим: аудио отправляется на сервер";
  }

  // ------------------------------------------------------------------- catalog
  async function loadCatalog() {
    try {
      const data = await api("/api/catalog");
      state.catalog = data;
      state.byId.clear();
      for (const s of data.sounds || []) {
        s.id = Number(s.id);
        s.items = s.items || [];
        for (const it of s.items) {
          it.soundId = s.id;
          it.icon = it.icon || `/static/icons/${it.id}.png`;
          it.rarity = Number(it.rarity) || 1;
          it.size = it.size || [1, 1];
        }
        state.byId.set(s.id, s);
      }
      els.catalogCount.textContent = `${data.soundCount || state.byId.size}`;
      renderCatalog();
    } catch (err) {
      els.catalogList.innerHTML = `<div class="loading">Не удалось загрузить каталог: ${esc(err.message)}</div>`;
      toast("Каталог не загрузился: " + err.message, "err");
    }
  }

  function renderCatalog() {
    if (!state.catalog) return;
    const q = (els.catalogSearch.value || "").trim().toLowerCase();
    const sounds = (state.catalog.sounds || []).filter((s) => {
      if (!q) return true;
      if (String(s.id).includes(q)) return true;
      if ((s.label || "").toLowerCase().includes(q)) return true;
      if ((s.pickup || "").toLowerCase().includes(q)) return true;
      if ((s.drop || "").toLowerCase().includes(q)) return true;
      return s.items.some((it) => (it.name || "").toLowerCase().includes(q));
    });
    els.catalogList.innerHTML = "";
    if (!sounds.length) {
      els.catalogList.innerHTML = '<div class="loading">Ничего не найдено.</div>';
      return;
    }
    const frag = document.createDocumentFragment();
    for (const s of sounds) {
      const card = document.createElement("div");
      card.className = "cat-card";
      card.dataset.soundId = String(s.id);

      const head = document.createElement("div");
      head.className = "cat-head";
      head.title = "Открыть все предметы";

      const id = document.createElement("span");
      id.className = "cat-id";
      id.textContent = `ID ${s.id}`;

      const name = document.createElement("div");
      name.className = "cat-name";
      const b = document.createElement("b");
      b.textContent = s.label || `Звук ${s.id}`;
      const small = document.createElement("small");
      small.textContent = `${s.itemCount} ${plural(s.itemCount, "предмет", "предмета", "предметов")}`;
      name.append(b, small);

      const count = document.createElement("span");
      count.className = "cat-count";
      count.textContent = `${s.items.length}`;

      const play = document.createElement("div");
      play.className = "cat-play";
      for (const dir of ["up", "down"]) {
        if (!(dir === "up" ? s.pickup : s.drop)) continue;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "play-btn";
        btn.textContent = dir === "up" ? "U" : "D";
        btn.title = dir === "up" ? "Прослушать звук поднятия" : "Прослушать звук положения";
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          playSound(s.id, dir);
        });
        play.appendChild(btn);
      }

      head.append(id, name, count, play);
      head.addEventListener("click", () => openItems(s.id));
      card.appendChild(head);

      const icons = document.createElement("div");
      icons.className = "cat-icons";
      const shown = s.items.slice(0, 11);
      for (const it of shown) {
        const wrap = document.createElement("div");
        wrap.className = `cat-icon rarity-${it.rarity}`;
        wrap.title = `${it.name} · ${it.size[0]}×${it.size[1]} · ${it.rarityName || ""}`;
        const img = document.createElement("img");
        img.src = it.icon;
        img.alt = it.name;
        img.loading = "lazy";
        img.onerror = () => { img.style.display = "none"; };
        wrap.appendChild(img);
        icons.appendChild(wrap);
      }
      if (s.items.length > shown.length) {
        const more = document.createElement("div");
        more.className = "cat-empty";
        more.textContent = `+${s.items.length - shown.length}`;
        icons.appendChild(more);
      }
      if (!s.items.length) {
        const empty = document.createElement("div");
        empty.className = "cat-empty";
        empty.textContent = "Нет предметов для этого звука";
        icons.appendChild(empty);
      }
      card.appendChild(icons);
      frag.appendChild(card);
    }
    els.catalogList.appendChild(frag);
  }

  // --------------------------------------------------------------------- items
  function itemCard(item) {
    const card = document.createElement("div");
    card.className = `item-card rarity-${item.rarity}`;
    card.style.setProperty("--w", String(item.size[0] || 1));
    card.style.setProperty("--h", String(item.size[1] || 1));
    const art = document.createElement("div");
    art.className = "item-art";
    const img = document.createElement("img");
    img.src = item.icon;
    img.alt = item.name;
    img.loading = "lazy";
    img.onerror = () => { img.style.display = "none"; };
    art.appendChild(img);
    const name = document.createElement("div");
    name.className = "item-name";
    name.textContent = item.name;
    const meta = document.createElement("div");
    meta.className = "item-meta";
    const stars = document.createElement("span");
    stars.className = "stars";
    stars.textContent = "★".repeat(Math.max(1, Math.min(6, item.rarity)));
    const price = document.createElement("span");
    price.className = "price";
    price.textContent = item.price ? item.price.toLocaleString("ru-RU") : "—";
    meta.append(stars, price);
    card.append(art, name, meta);
    return card;
  }

  function openItems(soundId) {
    const sound = state.byId.get(Number(soundId));
    if (!sound) return;
    els.modalId.textContent = `ID ${sound.id}`;
    els.modalTitle.textContent = sound.label || `Звук ${sound.id}`;
    els.modalSub.textContent = `${sound.itemCount} ${plural(sound.itemCount, "предмет", "предмета", "предметов")} · звук поднятия и положения`;
    els.modalPreview.innerHTML = "";
    for (const dir of ["up", "down"]) {
      if (!(dir === "up" ? sound.pickup : sound.drop)) continue;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn small ghost";
      btn.textContent = dir === "up" ? "▶ ПОДНЯТ" : "▶ ПОЛОЖИТЬ";
      btn.addEventListener("click", () => playSound(sound.id, dir));
      els.modalPreview.appendChild(btn);
    }
    els.modalItems.innerHTML = "";
    if (!sound.items.length) {
      els.modalItems.innerHTML = '<div class="empty-items">Для этого звука нет предметов в каталоге.</div>';
    } else {
      const groups = new Map();
      for (const it of sound.items) {
        const key = `${it.size[0]}×${it.size[1]}`;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(it);
      }
      const sorted = [...groups.entries()].sort((a, b) => {
        const aa = a[1][0].size[0] * a[1][0].size[1];
        const bb = b[1][0].size[0] * b[1][0].size[1];
        if (aa !== bb) return bb - aa;
        return a[0].localeCompare(b[0]);
      });
      for (const [key, items] of sorted) {
        const group = document.createElement("section");
        group.className = "items-group";
        const h = document.createElement("h4");
        h.textContent = `ЗАНИМАЮТ ${key}`;
        const row = document.createElement("div");
        row.className = "items-row";
        items.sort((a, b) => (b.rarity - a.rarity) || (b.price - a.price));
        for (const it of items) row.appendChild(itemCard(it));
        group.append(h, row);
        els.modalItems.appendChild(group);
      }
    }
    showModal(els.itemsModal);
  }

  function showModal(modal) {
    modal.classList.remove("hidden");
    document.body.classList.add("modal-open");
  }
  function closeModals() {
    els.itemsModal.classList.add("hidden");
    els.settingsModal.classList.add("hidden");
    document.body.classList.remove("modal-open");
  }

  // -------------------------------------------------------------------- verdict
  function renderIdle(text = "Слушаю звуки предметов...", sub = "Поднесите предмет к торговцу или откройте контейнер") {
    els.verdict.classList.remove("has-hit");
    els.verdict.innerHTML = `
      <div class="verdict-idle">
        <div class="eq" aria-hidden="true">${"<i></i>".repeat(12)}</div>
        <p>${esc(text)}</p>
        <small>${esc(sub)}</small>
      </div>`;
  }

  function showDetection(det) {
    const sound = state.byId.get(Number(det.soundId));
    if (!sound) {
      toast(`Неизвестный звук ID ${det.soundId}`, "err");
      return;
    }
    state.lastSoundId = sound.id;
    state.lastDet = det;
    const pct = Math.max(0, Math.min(100, Math.round((det.confidence || 0) * 100)));
    const items = [...(sound.items || [])].sort((a, b) => (b.rarity - a.rarity) || (b.price - a.price));
    const shown = items.slice(0, 8);
    const more = items.length - shown.length;
    const dir = det.direction || "";
    const dirLabel = det.directionLabel || (dir === "up" ? "Поднят" : dir === "down" ? "Положить" : "Звук");
    const dirClass = dir === "up" ? "up" : dir === "down" ? "down" : "";
    const countLabel = `${sound.itemCount} ${plural(sound.itemCount, "предмет", "предмета", "предметов")}`;
    els.verdict.classList.add("has-hit");
    els.verdict.innerHTML = `
      <div class="hit" data-sound-id="${sound.id}">
        <div class="hit-id"><span>SOUND ID</span><b>${sound.id}</b></div>
        <div class="hit-main">
          <div class="hit-kicker">
            <span class="dir-badge ${dirClass}">${esc(dirLabel)}</span>
          </div>
          <h2>${esc(sound.label || "Звук " + sound.id)}</h2>
          <p class="hit-sub">${countLabel} · уверенность ${pct}%</p>
          <div class="hit-items" id="verdictItems"></div>
          ${more > 0 ? `<button class="hit-more" type="button" data-action="all">Все ${sound.itemCount} предметов →</button>` : ""}
        </div>
        <div class="hit-score">
          <div class="ring" style="--pct:${pct}"><b>${pct}%</b><small>уверенность</small></div>
          <div class="hit-stats">score <b>${(det.score || 0).toFixed(3)}</b><br>gap <b>${(det.gap || 0).toFixed(3)}</b><br>${det.votes || 0} кадров</div>
        </div>
      </div>`;
    const box = $("#verdictItems");
    for (const it of shown) {
      const cell = document.createElement("div");
      cell.className = `mini-item rarity-${it.rarity}`;
      cell.title = `${it.name} · ${it.size[0]}×${it.size[1]}`;
      const img = document.createElement("img");
      img.src = it.icon;
      img.alt = it.name;
      img.loading = "lazy";
      img.onerror = () => { img.style.display = "none"; };
      cell.appendChild(img);
      cell.addEventListener("click", () => openItems(sound.id));
      box.appendChild(cell);
    }
    if (more > 0) {
      const cell = document.createElement("button");
      cell.type = "button";
      cell.className = "mini-item more";
      cell.textContent = `+${more}`;
      cell.title = "Показать все предметы";
      cell.addEventListener("click", () => openItems(sound.id));
      box.appendChild(cell);
    }
    const all = $(".hit-more", els.verdict);
    if (all) all.addEventListener("click", () => openItems(sound.id));
    setBadge("НАЙДЕНО", "on");
    setTimeout(() => {
      if (state.localRunning || state.browser.running) setBadge("СЛУШАЮ", "on");
    }, 1400);
  }

  // -------------------------------------------------------------------- history
  function addHit(det) {
    const sound = state.byId.get(Number(det.soundId));
    if (!sound) return;
    const last = state.history[0];
    if (last) {
      if (last.det.soundId === det.soundId && Date.now() - last.at < 1100) {
        return;
      }
      if (
        det.source !== "file" &&
        last.det.soundId !== det.soundId &&
        Date.now() - last.at < 1600 &&
        (det.duration || 0) < 0.18 &&
        (det.score || 0) <= (last.det.score || 0) + 0.15
      ) {
        return;
      }
    }
    state.history.unshift({ det, sound, at: Date.now() });
    state.history = state.history.slice(0, 24);
    renderHistory();
    showDetection(det);
  }

  function renderHistory() {
    if (!state.history.length) {
      els.history.innerHTML = '<div class="empty">Пока пусто</div>';
      return;
    }
    els.history.innerHTML = "";
    const frag = document.createDocumentFragment();
    for (const row of state.history) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "history-row";
      const time = document.createElement("span");
      time.className = "h-time";
      time.textContent = timeString(row.at);
      const name = document.createElement("span");
      name.className = "h-name";
      const b = document.createElement("b");
      b.textContent = row.sound.label || `ID ${row.sound.id}`;
      const small = document.createElement("small");
      small.textContent = `ID ${row.sound.id} · ${row.det.directionLabel || "звук"} · ${row.sound.itemCount} ${plural(row.sound.itemCount, "предмет", "предмета", "предметов")}`;
      name.append(b, small);
      const conf = document.createElement("span");
      conf.className = "h-conf";
      conf.textContent = `${Math.round((row.det.confidence || 0) * 100)}%`;
      btn.append(time, name, conf);
      btn.addEventListener("click", () => {
        showDetection(row.det);
        els.verdict.scrollIntoView({ behavior: "smooth", block: "center" });
      });
      frag.appendChild(btn);
    }
    els.history.appendChild(frag);
  }

  // ------------------------------------------------------------------ playback
  function playSound(soundId, direction) {
    if (state.preview) {
      try { state.preview.pause(); } catch {}
      state.preview = null;
    }
    const audio = new Audio(`/api/sound/${soundId}/${direction}`);
    audio.volume = state.volume;
    state.preview = audio;
    audio.play().catch(() => {
      toast("Не удалось воспроизвести звук (файл не найден?)", "err");
    });
  }

  // --------------------------------------------------------------------- modal
  function openSettings() {
    renderSensitivityOptions();
    renderDiagnostics();
    showModal(els.settingsModal);
  }

  function renderSensitivityOptions() {
    els.sensitivityOptions.innerHTML = "";
    const presets = boot.presets || {};
    for (const [key, preset] of Object.entries(presets)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "sens-option" + (key === state.sensitivity ? " active" : "");
      const b = document.createElement("b");
      b.textContent = preset.label || key;
      const small = document.createElement("small");
      small.textContent = preset.description || "";
      btn.append(b, small);
      btn.addEventListener("click", async () => {
        state.sensitivity = key;
        localStorage.setItem("abi.sensitivity", key);
        renderSensitivityOptions();
        if (state.localRunning) {
          try {
            await api("/api/local/sensitivity", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ sensitivity: key }),
            });
          } catch (e) {
            toast("Не удалось сменить чувствительность: " + e.message, "err");
          }
        }
        toast(`Режим: ${preset.label || key}`, "info", 2200);
      });
      els.sensitivityOptions.appendChild(btn);
    }
  }

  function renderDiagnostics() {
    if (!els.diag) return;
    const h = state.health;
    const lib = h?.library || {};
    const local = boot.local
      ? `<span class="ok">доступен</span>`
      : `<span class="bad">недоступен</span> — ${esc(boot.localReason || "")}`;
    els.diag.innerHTML = `
      <div>Версия: <b>${esc(boot.version || "—")}</b></div>
      <div>Локальный захват: ${local}</div>
      <div>Обработка: <b>${h ? "онлайн" : "нет связи"}</b></div>
      <div>Библиотека: <b>${lib.sounds || 0}</b> звуков · <b>${lib.items || 0}</b> предметов · <b>${lib.templates || 0}</b> шаблонов</div>
      <div>Кэш шаблонов: <b>${lib.cacheHit ? "загружен" : "собран"}</b> за ${lib.buildSeconds || 0} c</div>
      <div>Безопасный контекст: <b>${window.isSecureContext ? "да" : "нет"}</b></div>`;
  }

  // --------------------------------------------------------------------- local
  async function refreshProcesses() {
    if (!boot.local) return;
    els.refreshProcesses.disabled = true;
    try {
      const data = await api("/api/local/processes");
      state.localProcesses = data.processes || [];
      els.processSelect.innerHTML = "";
      if (!state.localProcesses.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = "Процессы не найдены";
        els.processSelect.appendChild(opt);
        els.localHint.textContent = "Не удалось получить список процессов. Запустите игру и нажмите ⟳.";
        els.localHint.className = "hint warn";
        return;
      }
      const game = data.game;
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "— выберите процесс —";
      els.processSelect.appendChild(placeholder);
      for (const p of state.localProcesses) {
        const opt = document.createElement("option");
        opt.value = String(p.pid);
        opt.textContent = `${p.name} · PID ${p.pid}${p.isGame ? " · ИГРА" : ""}`;
        els.processSelect.appendChild(opt);
      }
      if (game) {
        els.processSelect.value = String(game.pid);
        els.localHint.textContent = `Игра найдена: ${game.name} (PID ${game.pid}). Захватывается только её звук.`;
        els.localHint.className = "hint";
      } else {
        els.processSelect.value = "";
        els.localHint.textContent = "Игра не найдена. Запустите Arena Breakout: Infinite и нажмите ⟳, либо выберите процесс вручную.";
        els.localHint.className = "hint warn";
      }
      if (state.localRunning) {
        els.localHint.textContent = `Слушаю: ${state.localStatus?.process || "выбранный процесс"}. Захватывается только он.`;
        els.localHint.className = "hint";
        if (state.localStatus?.pid) {
          els.processSelect.value = String(state.localStatus.pid);
        }
      }
    } catch (err) {
      toast("Список процессов: " + err.message, "err");
    } finally {
      els.refreshProcesses.disabled = false;
    }
  }

  async function startLocal() {
    if (!boot.local) {
      toast("Локальный захват доступен только при запуске сайта на игровом ПК (start.bat).", "err");
      return;
    }
    const pid = Number(els.processSelect.value || 0);
    if (!pid) {
      toast("Выберите процесс игры.", "err");
      return;
    }
    const name = els.processSelect.options[els.processSelect.selectedIndex]?.textContent || "";
    els.localStartBtn.disabled = true;
    try {
      const st = await api("/api/local/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pid, name: name.split(" · ")[0], sensitivity: state.sensitivity }),
      });
      if (!st.running) throw new Error(st.error || "Захват не запустился");
      state.localRunning = true;
      state.localSince = 0;
      state.localStatus = st;
      state.tracker.reset();
      els.localStartBtn.classList.add("hidden");
      els.localStopBtn.classList.remove("hidden");
      setBadge("СЛУШАЮ", "on");
      setModeChip();
      els.localHint.textContent = `Слушаю: ${st.process || name}. Первые ~1 секунда — прогрев WASAPI, затем звук идёт непрерывно.`;
      els.localHint.className = "hint";
      renderIdle("Слушаю только игру...", "Захват идёт из выбранного процесса, без системного микса");
      toast(`Слушаю: ${st.process || name} (прогрев ~1 с)`, "ok");
      scheduleLocalPoll(250);
    } catch (err) {
      toast("Не удалось начать захват: " + err.message, "err");
    } finally {
      els.localStartBtn.disabled = false;
    }
  }

  async function stopLocal(silent = false) {
    state.localRunning = false;
    if (state.localPoll) {
      clearTimeout(state.localPoll);
      state.localPoll = null;
    }
    try {
      await api("/api/local/stop", { method: "POST" });
    } catch {}
    els.localStartBtn.classList.remove("hidden");
    els.localStopBtn.classList.add("hidden");
    if (!silent) toast("Захват остановлен", "info");
    if (!silent && boot.local) refreshProcesses();
    setBadge("ОЖИДАНИЕ");
    state.levelDb = -120;
    state.spectrum = new Array(32).fill(0.01);
    els.meterInfo.textContent = "—";
    renderIdle();
    setModeChip();
  }

  function scheduleLocalPoll(delay) {
    if (state.localPoll) clearTimeout(state.localPoll);
    state.localPoll = setTimeout(pollLocal, delay);
  }

  async function pollLocal() {
    if (!state.localRunning) return;
    try {
      const st = await api("/api/local/status");
      state.localStatus = st;
      if (!st.running) {
        state.localRunning = false;
        els.localStartBtn.classList.remove("hidden");
        els.localStopBtn.classList.add("hidden");
        setBadge(st.error ? "ОШИБКА" : "ОЖИДАНИЕ", st.error ? "err" : "");
        if (st.error) toast(st.error, "err");
        renderIdle();
        setModeChip();
        return;
      }
      state.levelDb = Number(st.levelDb ?? -120);
      if (Array.isArray(st.spectrum) && st.spectrum.length) state.spectrum = st.spectrum;
      els.meterInfo.textContent = `${st.passes || 0} проходов · ${st.analyzeMs || 0} мс`;
      setBadge("СЛУШАЮ", "on");
      const ev = await api(`/api/local/events?since=${state.localSince}`);
      if (ev.events && ev.events.length) {
        state.localSince = ev.lastId || state.localSince;
        for (const det of ev.events) addHit(det);
      }
    } catch (err) {
      if (!state.errors.has(err.message)) {
        state.errors.add(err.message);
        toast("Опрос захвата: " + err.message, "err");
      }
    }
    if (state.localRunning) scheduleLocalPoll(boot.pollMs || 500);
  }

  // ------------------------------------------------------------------- browser
  async function startBrowser() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
      toast("Браузер не поддерживает захват экрана. Используйте Chrome/Edge или локальный режим.", "err");
      return;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: 1 },
        audio: {
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
          channelCount: 1,
        },
      });
    } catch (err) {
      if (err.name === "NotAllowedError") toast("Выбор экрана отменён.", "info");
      else toast("Не удалось получить звук: " + err.message, "err");
      return;
    }
    const audioTracks = stream.getAudioTracks();
    if (!audioTracks.length) {
      stream.getTracks().forEach((t) => t.stop());
      toast("В выбранном окне нет аудио. Выберите «Весь экран» и включите «Поделиться системным звуком».", "err", 7000);
      return;
    }
    try {
      stream.getVideoTracks().forEach((t) => t.stop());
      const AC = window.AudioContext || window.webkitAudioContext;
      const ctx = new AC({ sampleRate: 48000, latencyHint: "interactive" });
      await ctx.resume();
      const source = ctx.createMediaStreamSource(new MediaStream(audioTracks));
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 2048;
      analyser.smoothingTimeConstant = 0.55;
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      const gain = ctx.createGain();
      gain.gain.value = 0;
      source.connect(analyser);
      source.connect(processor);
      processor.connect(gain);
      gain.connect(ctx.destination);
      const b = state.browser;
      b.running = true;
      b.ctx = ctx;
      b.stream = stream;
      b.processor = processor;
      b.source = source;
      b.analyser = analyser;
      b.gain = gain;
      b.chunks = 0;
      b.buffer = [];
      b.bufferLen = 0;
      b.totalSamples = 0;
      b.sampleRate = ctx.sampleRate;
      b.lastSend = 0;
      b.sending = false;
      b.startedAt = Date.now();
      state.tracker.reset();
      processor.onaudioprocess = browserAudioProcess;
      audioTracks[0].addEventListener("ended", () => {
        if (state.browser.running) {
          stopBrowser();
          toast("Захват экрана остановлен.", "info");
        }
      });
      els.browserStartBtn.classList.add("hidden");
      els.browserStopBtn.classList.remove("hidden");
      setBadge("СЛУШАЮ", "on");
      setModeChip();
      renderIdle("Слушаю системный звук...", "Лучше всего работает с включённым «Поделиться звуком»");
      toast("Захват запущен. Играйте — звуки будут появляться в истории.", "ok");
    } catch (err) {
      stream.getTracks().forEach((t) => t.stop());
      toast("Ошибка инициализации аудио: " + err.message, "err");
    }
  }

  function browserAudioProcess(event) {
    const b = state.browser;
    if (!b.running) return;
    const input = event.inputBuffer;
    const n = input.length;
    const channels = input.numberOfChannels;
    const mono = new Float32Array(n);
    for (let ch = 0; ch < channels; ch++) {
      const data = input.getChannelData(ch);
      for (let i = 0; i < n; i++) mono[i] += data[i] / channels;
    }
    b.buffer.push(mono);
    b.bufferLen += n;
    b.totalSamples += n;
    // keep at most ~2.4 s
    const maxSamples = Math.floor(b.sampleRate * 2.4);
    while (b.bufferLen > maxSamples && b.buffer.length > 1) {
      b.bufferLen -= b.buffer.shift().length;
    }
    const now = performance.now();
    if (b.bufferLen < b.sampleRate * 1.5 || now - b.lastSend < 700 || b.sending) return;
    const need = Math.floor(b.sampleRate * 1.5);
    const merged = new Float32Array(need);
    let offset = need;
    for (let i = b.buffer.length - 1; i >= 0 && offset > 0; i--) {
      const chunk = b.buffer[i];
      const take = Math.min(chunk.length, offset);
      offset -= take;
      merged.set(chunk.subarray(chunk.length - take), offset);
    }
    if (offset > 0) return;
    let peak = 0;
    let sum = 0;
    for (let i = 0; i < merged.length; i++) {
      const v = merged[i];
      peak = Math.max(peak, Math.abs(v));
      sum += v * v;
    }
    const rms = Math.sqrt(sum / merged.length);
    if (rms < 0.0007 || peak < 0.002) return;
    b.lastSend = now;
    b.sending = true;
    b.chunks += 1;
    const chunkStart = Math.max(0, (b.totalSamples - need) / b.sampleRate);
    sendBrowserChunk(merged, b.sampleRate, chunkStart).finally(() => { b.sending = false; });
  }

  async function sendBrowserChunk(samples, sampleRate, chunkStart) {
    try {
      const wav = floatToWav(samples, sampleRate);
      const form = new FormData();
      form.append("audio", new Blob([wav], { type: "audio/wav" }), "chunk.wav");
      form.append("sensitivity", state.sensitivity);
      const data = await api("/api/recognize", { method: "POST", body: form });
      if (!data.detections || !data.detections.length) return;
      const confirmed = state.tracker.feed(data.detections, chunkStart);
      for (const det of confirmed) addHit(det);
      if (confirmed.length === 0) {
        const top = data.detections[0];
        if (top && top.confidence > 0.6) {
          els.liveMeta.textContent = `кандидат: ID ${top.soundId} · ${(top.score || 0).toFixed(2)}`;
        }
      }
    } catch (err) {
      if (!state.errors.has(err.message)) {
        state.errors.add(err.message);
        toast("Распознавание: " + err.message, "err");
      }
    }
  }

  function stopBrowser(silent = false) {
    const b = state.browser;
    if (!b.running) return;
    b.running = false;
    try { b.processor && (b.processor.onaudioprocess = null); } catch {}
    try { b.source && b.source.disconnect(); } catch {}
    try { b.processor && b.processor.disconnect(); } catch {}
    try { b.analyser && b.analyser.disconnect(); } catch {}
    try { b.gain && b.gain.disconnect(); } catch {}
    try { b.ctx && b.ctx.close(); } catch {}
    try { b.stream && b.stream.getTracks().forEach((t) => t.stop()); } catch {}
    b.ctx = null;
    b.stream = null;
    b.processor = null;
    b.source = null;
    b.analyser = null;
    b.gain = null;
    b.buffer = [];
    b.bufferLen = 0;
    b.sending = false;
    els.browserStartBtn.classList.remove("hidden");
    els.browserStopBtn.classList.add("hidden");
    setBadge("ОЖИДАНИЕ");
    state.levelDb = -120;
    state.spectrum = new Array(32).fill(0.01);
    els.meterInfo.textContent = "—";
    renderIdle();
    setModeChip();
    if (!silent) toast("Захват остановлен", "info");
  }

  function floatToWav(float32, sampleRate) {
    const buffer = new ArrayBuffer(44 + float32.length * 2);
    const view = new DataView(buffer);
    const writeStr = (offset, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + float32.length * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, float32.length * 2, true);
    let offset = 44;
    for (let i = 0; i < float32.length; i++) {
      const s = Math.max(-1, Math.min(1, float32[i]));
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      offset += 2;
    }
    return new Uint8Array(buffer);
  }

  // ---------------------------------------------------------------- file input
  async function handleFile(file) {
    if (!file) return;
    if (file.size > 32 * 1024 * 1024) {
      toast("Файл больше 32 МБ.", "err");
      return;
    }
    els.uploadResult.innerHTML = `<div class="result-line">Распознаю <b>${esc(file.name)}</b>...</div>`;
    const form = new FormData();
    form.append("audio", file, file.name);
    form.append("sensitivity", state.sensitivity);
    try {
      const data = await api("/api/recognize", { method: "POST", body: form });
      if (!data.detections || !data.detections.length) {
        els.uploadResult.innerHTML = `<div class="result-line">В файле не найдено знакомых звуков (${data.duration?.toFixed(1) || "?"} с).</div>`;
        return;
      }
      const bySound = new Map();
      for (const det of data.detections) {
        const old = bySound.get(det.soundId);
        if (!old) bySound.set(det.soundId, { det, count: 1 });
        else {
          old.count += 1;
          if ((det.confidence || 0) > (old.det.confidence || 0)) old.det = det;
        }
      }
      const uniqueHits = [...bySound.values()].sort((a, b) => (b.det.confidence || 0) - (a.det.confidence || 0));
      const soundWord = plural(uniqueHits.length, "звук", "звука", "звуков");
      els.uploadResult.innerHTML = `<div class="result-line">Распознано <b>${uniqueHits.length}</b> ${soundWord} · ${data.detections.length} событий · ${data.elapsedMs || 0} мс · ${(data.duration || 0).toFixed(1)} с</div>`;
      const box = document.createElement("div");
      box.className = "upload-hits";
      for (const hit of uniqueHits.slice(0, 16)) {
        const det = hit.det;
        const sound = state.byId.get(det.soundId);
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "upload-hit";
        const id = document.createElement("span");
        id.className = "u-id";
        id.textContent = `ID ${det.soundId}`;
        const name = document.createElement("span");
        name.className = "u-name";
        name.textContent = (sound?.label || det.sound?.label || "Звук") + (hit.count > 1 ? ` ×${hit.count}` : "");
        const conf = document.createElement("span");
        conf.className = "u-conf";
        conf.textContent = `${Math.round((det.confidence || 0) * 100)}%`;
        chip.append(id, name, conf);
        chip.addEventListener("click", () => {
          addHit(det);
          els.verdict.scrollIntoView({ behavior: "smooth", block: "center" });
        });
        box.appendChild(chip);
      }
      els.uploadResult.appendChild(box);
      toast(`Файл обработан: ${data.detections.length} совпадений`, "ok");
    } catch (err) {
      els.uploadResult.innerHTML = `<div class="result-line" style="color:var(--red)">Ошибка: ${esc(err.message)}</div>`;
    }
  }

  // ------------------------------------------------------------------ spectrum
  const canvas = els.spectrum;
  const cctx = canvas.getContext("2d");
  let canvasW = 0;
  let canvasH = 72;
  let dpr = 1;

  function resizeCanvas() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rect = canvas.getBoundingClientRect();
    canvasW = Math.max(100, Math.floor(rect.width));
    canvasH = 72;
    canvas.width = Math.floor(canvasW * dpr);
    canvas.height = Math.floor(canvasH * dpr);
    cctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function measureBrowser() {
    const b = state.browser;
    if (!b.analyser) return null;
    const bins = new Uint8Array(b.analyser.frequencyBinCount);
    b.analyser.getByteFrequencyData(bins);
    const time = new Float32Array(b.analyser.fftSize);
    b.analyser.getFloatTimeDomainData(time);
    let sum = 0;
    for (let i = 0; i < time.length; i++) sum += time[i] * time[i];
    const rms = Math.sqrt(sum / time.length);
    const db = 20 * Math.log10(Math.max(rms, 1e-7));
    const bars = new Array(32).fill(0);
    const nyquist = b.ctx ? b.ctx.sampleRate / 2 : 24000;
    for (let k = 0; k < 32; k++) {
      const f0 = 40 * Math.pow(16000 / 40, k / 32);
      const f1 = 40 * Math.pow(16000 / 40, (k + 1) / 32);
      const i0 = Math.max(0, Math.floor((f0 / nyquist) * bins.length));
      const i1 = Math.min(bins.length, Math.max(i0 + 1, Math.ceil((f1 / nyquist) * bins.length)));
      let m = 0;
      for (let i = i0; i < i1; i++) m = Math.max(m, bins[i]);
      bars[k] = Math.max(0.015, Math.min(1, (m / 255) ** 1.25));
    }
    return { bars, db };
  }

  function drawSpectrum() {
    if (!canvasW) resizeCanvas();
    const bars = state.shownSpectrum;
    cctx.clearRect(0, 0, canvasW, canvasH);
    // baseline grid
    cctx.fillStyle = "rgba(255,255,255,0.035)";
    for (let y = 12; y < canvasH; y += 12) cctx.fillRect(0, y, canvasW, 1);
    const gap = 3;
    const barW = Math.max(2, (canvasW - gap * (bars.length - 1)) / bars.length);
    for (let i = 0; i < bars.length; i++) {
      const v = Math.max(0.015, Math.min(1, bars[i]));
      const h = Math.max(2, v * (canvasH - 8));
      const x = i * (barW + gap);
      const y = canvasH - h;
      const g = cctx.createLinearGradient(0, canvasH, 0, 0);
      if (i < 10) {
        g.addColorStop(0, "#1c6f7a");
        g.addColorStop(1, "#67e8f9");
      } else if (i < 23) {
        g.addColorStop(0, "#1f7a4d");
        g.addColorStop(1, "#4ade80");
      } else {
        g.addColorStop(0, "#8a6a00");
        g.addColorStop(1, "#ffd23f");
      }
      cctx.fillStyle = g;
      cctx.fillRect(x, y, barW, h);
      cctx.fillStyle = "rgba(255,255,255,0.16)";
      cctx.fillRect(x, y, barW, Math.min(2, h));
    }
    // 0 dB line
    cctx.fillStyle = "rgba(255,210,63,0.18)";
    cctx.fillRect(0, 1, canvasW, 1);
  }

  function frame() {
    let target = state.spectrum;
    if (state.browser.running) {
      const m = measureBrowser();
      if (m) {
        target = m.bars;
        state.levelDb = m.db;
      }
    }
    for (let i = 0; i < state.shownSpectrum.length; i++) {
      const t = target[i] ?? 0.015;
      state.shownSpectrum[i] += (t - state.shownSpectrum[i]) * 0.24;
    }
    drawSpectrum();
    const db = Number(state.levelDb);
    els.levelText.textContent = formatDb(db);
    els.levelText.style.color = db > -8 ? "var(--red)" : db > -20 ? "var(--amber)" : "var(--green)";
    requestAnimationFrame(frame);
  }

  // -------------------------------------------------------------------- tracker
  class HitTracker {
    constructor() {
      this.pending = new Map();
      this.lastEmit = new Map();
      this.recent = [];
    }
    reset() {
      this.pending.clear();
      this.lastEmit.clear();
      this.recent = [];
    }
    feed(detections, baseTime) {
      const out = [];
      const now = Date.now() / 1000;
      const base = Number(baseTime || 0);
      for (const det of detections || []) {
        const sid = Number(det.soundId);
        const absStart = base + Number(det.start || 0);
        const absEnd = base + Number(det.end ?? det.start ?? 0);
        const abs = base + Number(det.peakTime ?? det.start ?? 0);
        const dur = Math.max(0, absEnd - absStart);
        if (dur < 0.035) continue;
        // A short decay-tail of a previously emitted sound is not a new item.
        let echo = false;
        for (const prev of this.recent) {
          if (now - prev.wall > 4) continue;
          if (
            prev.sid !== sid &&
            absStart >= prev.start - 0.06 &&
            absStart <= prev.start + 1.6 &&
            dur < 0.18 &&
            (det.score || 0) <= prev.score + 0.15
          ) {
            echo = true;
            break;
          }
        }
        if (echo) continue;
        const last = this.lastEmit.get(sid);
        if (last !== undefined && abs - last < 1.6) continue;
        const strong = (det.score || 0) >= 0.94 && (det.gap || 0) >= 0.18;
        const complete = dur >= 0.18 && (det.score || 0) >= 0.90 && (det.gap || 0) >= 0.15;
        if (strong || complete) {
          out.push(det);
          this.record(sid, absStart, abs, dur, det.score, now);
          continue;
        }
        const p = this.pending.get(sid);
        if (p && abs - p.lastAbs <= 1.0) {
          p.count += 1;
          p.lastAbs = Math.max(p.lastAbs, abs);
          if ((det.score || 0) > (p.best.score || 0)) p.best = det;
          if (p.count >= 2) {
            const best = p.best;
            const bStart = base + Number(best.start || 0);
            const bEnd = base + Number(best.end ?? best.start ?? 0);
            const bAbs = base + Number(best.peakTime ?? best.start ?? 0);
            out.push(best);
            this.record(sid, bStart, bAbs, Math.max(0, bEnd - bStart), best.score, now);
            this.pending.delete(sid);
          }
        } else {
          this.pending.set(sid, { count: 1, lastAbs: abs, best: det, seen: now });
        }
      }
      for (const [sid, p] of this.pending) {
        if (now - p.seen > 2.0) this.pending.delete(sid);
      }
      this.recent = this.recent.filter((r) => now - r.wall <= 4.0);
      return out;
    }
    record(sid, start, abs, duration, score, now) {
      this.lastEmit.set(sid, abs);
      this.recent.push({ sid, start, duration, score: Number(score) || 0, wall: now });
    }
  }

  state.tracker = new HitTracker();

  // ------------------------------------------------------------------- settings
  function bindSettings() {
    els.settingsBtn.addEventListener("click", openSettings);
    els.settingsClose.addEventListener("click", closeModals);
    els.settingsModal.addEventListener("click", (e) => {
      if (e.target === els.settingsModal) closeModals();
    });
    els.volumeSlider.value = String(state.volume);
    els.volumeLabel.textContent = `${Math.round(state.volume * 100)}%`;
    els.volumeSlider.addEventListener("input", () => {
      state.volume = Number(els.volumeSlider.value);
      els.volumeLabel.textContent = `${Math.round(state.volume * 100)}%`;
      localStorage.setItem("abi.volume", String(state.volume));
    });
  }

  // ---------------------------------------------------------------------- init
  async function init() {
    els.versionText.textContent = `v${boot.version || ""}`;
    if (!boot.local) {
      els.tabLocal.classList.add("disabled");
      els.localStartBtn.disabled = true;
      els.processSelect.disabled = true;
      els.refreshProcesses.disabled = true;
      els.localHint.textContent = boot.localReason || "Локальный режим доступен только на игровом ПК.";
      els.localHint.className = "hint warn";
      els.browserHint.textContent =
        "Сайт запущен на сервере, поэтому режим «только игра» недоступен. " +
        "Запустите start.bat на компьютере с игрой, чтобы захватывать только UAGame.exe.";
    }
    setMode(state.mode, true);
    if (!window.isSecureContext) {
      els.browserStartBtn.disabled = true;
      els.browserHint.textContent =
        "Страница открыта по HTTP: Chrome не даст захват экрана/звука. " +
        "Нужен HTTPS (домен + сертификат) или локальный запуск на 127.0.0.1. " +
        "Проверка готовой записи работает и так.";
      els.browserHint.className = "hint warn";
    }
    bindSettings();
    bindEvents();
    resizeCanvas();
    window.addEventListener("resize", resizeCanvas);
    requestAnimationFrame(frame);
    await loadCatalog();
    await loadHealth();
    if (boot.local) refreshProcesses();
  }

  async function loadHealth() {
    try {
      state.health = await api("/api/health");
      renderDiagnostics();
      if (boot.local && state.health.live && state.health.live.running) {
        adoptLiveSession(state.health.live);
      }
    } catch {}
  }

  function adoptLiveSession(st) {
    if (!st || !st.running || state.localRunning) return;
    state.localRunning = true;
    state.localSince = 0;
    state.localStatus = st;
    els.localStartBtn.classList.add("hidden");
    els.localStopBtn.classList.remove("hidden");
    setMode("local");
    setBadge("СЛУШАЮ", "on");
    setModeChip();
    els.localHint.textContent = `Слушаю: ${st.process || "процесс"}. Эта вкладка продолжает уже запущенный захват.`;
    els.localHint.className = "hint";
    renderIdle("Слушаю только игру...", "Захват уже запущен — история продолжит заполняться");
    scheduleLocalPoll(300);
    toast(`Продолжаю слушать: ${st.process || "игра"}`, "info");
  }

  function setMode(mode, initial = false) {
    if (mode === "local" && !boot.local) mode = "browser";
    state.mode = mode;
    els.tabLocal.classList.toggle("active", mode === "local");
    els.tabBrowser.classList.toggle("active", mode === "browser");
    els.tabLocal.setAttribute("aria-selected", String(mode === "local"));
    els.tabBrowser.setAttribute("aria-selected", String(mode === "browser"));
    els.localPane.classList.toggle("hidden", mode !== "local");
    els.browserPane.classList.toggle("hidden", mode !== "browser");
    setModeChip();
    if (!initial) setBadge(state.localRunning || state.browser.running ? "СЛУШАЮ" : "ОЖИДАНИЕ", state.localRunning || state.browser.running ? "on" : "");
  }

  async function switchMode(mode) {
    if (mode === state.mode) return;
    if (state.localRunning) await stopLocal(true);
    if (state.browser.running) stopBrowser(true);
    setMode(mode);
    if (mode === "browser") {
      renderIdle("Слушаю системный звук...", "Нажмите «Включить захват» и выберите экран");
    } else {
      renderIdle("Готов слушать только игру...", "Выберите процесс и нажмите «Начать слушать»");
    }
  }

  function bindEvents() {
    els.sourceTabs.addEventListener("click", (e) => {
      const tab = e.target.closest(".tab");
      if (!tab || tab.classList.contains("disabled")) return;
      switchMode(tab.dataset.source);
    });
    els.localStartBtn.addEventListener("click", startLocal);
    els.localStopBtn.addEventListener("click", () => stopLocal(false));
    els.refreshProcesses.addEventListener("click", refreshProcesses);
    els.browserStartBtn.addEventListener("click", startBrowser);
    els.browserStopBtn.addEventListener("click", () => stopBrowser(false));
    els.clearHistory.addEventListener("click", () => {
      state.history = [];
      renderHistory();
      renderIdle();
    });
    els.catalogSearch.addEventListener("input", renderCatalog);
    els.itemsClose.addEventListener("click", closeModals);
    els.itemsModal.addEventListener("click", (e) => {
      if (e.target === els.itemsModal) closeModals();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeModals();
    });
    els.dropzone.addEventListener("click", () => els.fileInput.click());
    els.dropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        els.fileInput.click();
      }
    });
    els.fileInput.addEventListener("change", () => {
      const f = els.fileInput.files && els.fileInput.files[0];
      if (f) handleFile(f);
      els.fileInput.value = "";
    });
    for (const ev of ["dragenter", "dragover"]) {
      els.dropzone.addEventListener(ev, (e) => {
        e.preventDefault();
        els.dropzone.classList.add("drag");
      });
    }
    for (const ev of ["dragleave", "drop"]) {
      els.dropzone.addEventListener(ev, (e) => {
        e.preventDefault();
        els.dropzone.classList.remove("drag");
      });
    }
    els.dropzone.addEventListener("drop", (e) => {
      const f = e.dataTransfer?.files?.[0];
      if (f) handleFile(f);
    });
    window.addEventListener("beforeunload", () => {
      if (state.browser.running) stopBrowser(true);
      if (state.localRunning) {
        try { navigator.sendBeacon("/api/local/stop"); } catch {}
      }
    });
  }

  init();
})();
