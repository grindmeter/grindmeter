/* Fenêtre de l'appli (pywebview) : onglets Accueil / Stats / À propos.
   Hors de la fenêtre (`mctime dashboard`), ce fichier ne fait rien : la page Stats reste seule. */
"use strict";
(function () {
  let T = {};
  let tab = "home";
  let state = null;
  let dialog = null;   // { choice (id opaque), path (affichage), error, launchers, suggestions, after }
  const q = (id) => document.getElementById(id);
  const api = () => window.pywebview.api;
  const tr = (key, params) => {
    let s = T[key] || key;
    for (const [k, v] of Object.entries(params || {})) s = s.split(`{${k}}`).join(v);
    return s;
  };
  const e = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function renderTabs() {
    const tabs = [["home", "ui.tab.home"], ["stats", "ui.tab.stats"], ["settings", "ui.tab.settings"], ["privacy", "ui.tab.privacy"], ["about", "ui.tab.about"]];
    q("tabs").innerHTML = tabs.map(([id, key]) =>
      `<button type="button" role="tab" data-tab="${id}" aria-selected="${tab === id}">${e(tr(key))}</button>`).join("");
    q("export-csv").textContent = tr("ui.stats.export");      // suit aussi un changement de langue
  }

  function showTab(id) {
    tab = id;
    for (const name of ["home", "stats", "settings", "privacy", "about"]) q(`pane-${name}`).hidden = name !== id;
    renderTabs();
    if (id === "home") refresh();
    if (id === "stats" && window.reloadStats) window.reloadStats();
    if (id === "settings") renderSettings();
    if (id === "privacy") renderPrivacy();
    if (id === "about") renderAbout();
  }
  window.showTab = showTab;

  /* --- Accueil -------------------------------------------------------------------------- */
  async function refresh() {
    try { state = await api().get_state(); } catch (err) { return; }
    if (tab === "home") renderHome();
  }

  function promptHtml(p) {
    const k = p.kind;
    const action = k === "paused" ? "resume" : "add-folder";
    return `<div class="prompt" data-kind="${e(k)}" data-pid="${p.pid}">
      <div class="prompt-text"><strong>${e(tr(`ui.prompt.${k}.title`))}</strong>
        <span>${e(k === "paused" ? tr("ui.prompt.paused.body", { instance: p.instance }) : tr("ui.prompt.unknown.body"))}</span></div>
      <div class="prompt-actions">
        <button type="button" class="btn primary" data-action="${action}">${e(tr(`ui.prompt.${k}.action`))}</button>
        <button type="button" class="btn" data-action="dismiss">${e(tr("ui.prompt.dismiss"))}</button>
      </div></div>`;
  }

  function renderHome() {
    const s = state;
    if (!s) return;
    const games = s.games.length
      ? `<ul class="games">${s.games.map((g) => `<li>${e(g.label)}</li>`).join("")}</ul>`
      : `<p class="hint">${e(tr(s.identifying ? "ui.home.identifying" : "ui.home.no_games"))}</p>`;
    q("pane-home").innerHTML = `
      ${s.prompts.map(promptHtml).join("")}
      <section class="card hero">
        <div class="hero-main">
          <span class="dot ${e(s.state)}" aria-hidden="true"></span>
          <div>
            <h1>${e(tr(s.tracking ? "ui.home.on" : "ui.home.off"))}</h1>
            ${s.error ? `<p class="error-text">${e(s.status)}</p>` : s.tracking ? "" : `<p class="hint">${e(tr("ui.home.hint_off"))}</p>`}
          </div>
        </div>
        <label class="toggle big">
          <input type="checkbox" id="tracking-toggle" ${s.tracking ? "checked" : ""}>
          <span class="track" aria-hidden="true"></span>
          <span class="sr">${e(tr("ui.home.toggle"))}</span>
        </label>
      </section>
      <section class="card">
        <div class="card-head"><h2>${e(tr("ui.home.games"))}</h2>${s.today ? `<p class="hint">${e(s.today)}</p>` : ""}</div>
        ${games}
      </section>`;
  }

  function dialogHtml() {
    const d = dialog;
    return `<div class="overlay" id="dialog-overlay"><div class="dialog" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
      <h2 id="dlg-title">${e(tr("ui.dialog.title"))}</h2>
      <p>${e(tr("ui.dialog.help"))}</p>
      ${d.suggestions.length ? `<div class="suggest"><p><strong>${e(tr(d.suggestions.length > 1 ? "ui.dialog.suggest_many" : "ui.dialog.suggest"))}</strong></p>
        ${d.suggestions.map((sg) => `<div class="row"><code class="path">${e(sg.path)}</code>
          <button type="button" class="btn small primary" data-suggest="${e(sg.id)}">${e(tr("ui.dialog.suggest_use"))}</button></div>`).join("")}</div>` : ""}
      <div class="row">
        <button type="button" class="btn" data-action="pick">${e(tr("ui.dialog.pick"))}</button>
        ${d.path ? `<code class="path">${e(d.path)}</code>` : ""}
      </div>
      ${d.launchers.length ? `<div class="row wrap"><span class="hint">${e(tr("ui.dialog.launchers"))} :</span>
        ${d.launchers.map((l) => `<button type="button" class="btn small" data-launcher="${e(l.key)}">${e(l.label)}</button>`).join("")}</div>` : ""}
      ${d.error ? `<p class="error-text">${e(d.error)}</p>` : ""}
      <div class="row end">
        <button type="button" class="btn" data-action="cancel">${e(tr("ui.dialog.cancel"))}</button>
        <button type="button" class="btn primary" data-action="confirm" ${d.path ? "" : "disabled"}>${e(tr("ui.dialog.confirm"))}</button>
      </div></div></div>`;
  }

  function renderDialog() { q("dialog-root").innerHTML = dialog ? dialogHtml() : ""; }

  async function openDialog(pid, after) {
    let launchers = [], suggestions = [];
    try { launchers = await api().launcher_folders(); } catch (err) { /* sans lanceurs */ }
    try { suggestions = await api().suggest_folders(pid); } catch (err) { /* sans suggestions */ }
    dialog = { choice: null, path: null, error: null, launchers, suggestions, after };
    renderDialog();
  }

  async function onAction(btn) {
    const action = btn.dataset.action;
    const prompt = btn.closest(".prompt");
    if (action === "resume") { state = await api().set_tracking(true); renderHome(); }
    else if (action === "add-folder") await openDialog(Number(prompt.dataset.pid), refresh);
    else if (action === "dismiss") { await api().dismiss_prompt(prompt.dataset.kind, Number(prompt.dataset.pid)); refresh(); }
  }

  async function onDialogAction(action) {
    if (action === "pick") {
      const picked = await api().pick_folder();     // {id, path} : la page ne renvoie que l'id
      if (picked && picked.id) { dialog.choice = picked.id; dialog.path = picked.path; dialog.error = null; renderDialog(); }
    } else if (action === "cancel") { dialog = null; renderDialog(); }
    else if (action === "confirm" && dialog && dialog.choice) {
      const res = await api().add_instance(dialog.choice);
      if (res.error) { dialog.error = res.error; renderDialog(); }
      else { const after = dialog.after; dialog = null; renderDialog(); if (after) await after(); }
    }
  }

  /* --- Réglages ------------------------------------------------------------------------- */
  let settings = null;

  const toggleHtml = (key, label, hint) => `<div class="setting">
      <div><div class="setting-label">${e(label)}</div>${hint ? `<p class="hint">${e(hint)}</p>` : ""}</div>
      <label class="toggle"><input type="checkbox" data-setting="${key}" ${settings[key] ? "checked" : ""}>
        <span class="track" aria-hidden="true"></span><span class="sr">${e(label)}</span></label></div>`;

  function aliasesHtml(kind) {
    const map = settings.aliases[kind] || {};
    const rows = Object.entries(map).map(([src, dst]) => `<div class="row alias-row">
        <code>${e(src)}</code><span aria-hidden="true">→</span><strong>${e(dst)}</strong>
        <button type="button" class="btn small" data-alias-remove="${kind}" data-src="${e(src)}">${e(tr("ui.settings.remove"))}</button></div>`).join("");
    return `<div class="alias-block"><h3>${e(tr(`ui.settings.alias.${kind}`))}</h3>
      ${rows || `<p class="hint">${e(tr("ui.settings.alias.none"))}</p>`}
      <form class="row alias-form" data-alias-add="${kind}">
        <input type="text" name="src" placeholder="${e(tr("ui.settings.alias.src"))}" required>
        <span aria-hidden="true">→</span>
        <input type="text" name="dst" placeholder="${e(tr("ui.settings.alias.dst"))}" required>
        <button type="submit" class="btn small primary">${e(tr("ui.settings.alias.add"))}</button></form></div>`;
  }

  async function renderSettings() {
    try { settings = await api().get_settings(); plan = await api().get_plan(); } catch (err) { if (!settings) return; }
    const langs = ["auto", "fr", "en"].map((l) =>
      `<option value="${l}" ${settings.language === l ? "selected" : ""}>${e(tr(`ui.settings.lang.${l}`))}</option>`).join("");
    const inst = settings.instances.length
      ? settings.instances.map((i) => `<div class="row"><code class="path">${e(i.path)}</code>
          <button type="button" class="btn small" data-instance-remove="${e(i.id)}">${e(tr("ui.settings.remove"))}</button></div>`).join("")
      : `<p class="hint">${e(tr("ui.settings.instances.none"))}</p>`;
    q("pane-settings").innerHTML = `
      <section class="card"><div class="card-head"><h2>${e(tr("ui.settings.general"))}</h2></div>
        <div class="setting"><div class="setting-label">${e(tr("ui.settings.language"))}</div>
          <select id="setting-language" aria-label="${e(tr("ui.settings.language"))}">${langs}</select></div>
        ${toggleHtml("autostart", tr("ui.settings.autostart"), tr("ui.settings.autostart.hint"))}
        ${toggleHtml("include_afk", tr("ui.settings.include_afk"), tr("ui.settings.include_afk.hint", { n: settings.afk_minutes }))}
        <div class="setting"><div><div class="setting-label">${e(tr("ui.settings.afk_minutes"))}</div>
          <p class="hint">${e(tr("ui.settings.afk_minutes.hint"))}</p></div>
          <select id="setting-afk" aria-label="${e(tr("ui.settings.afk_minutes"))}">${settings.afk_choices.map((m) =>
            `<option value="${m}" ${settings.afk_minutes === m ? "selected" : ""}>${e(tr("ui.settings.minutes", { n: m }))}</option>`).join("")}</select></div>
        <div class="setting"><div><div class="setting-label">${e(tr("ui.settings.time_format"))}</div>
          <p class="hint">${e(tr("ui.settings.time_format.hint"))}</p></div>
          <select id="setting-time-format" aria-label="${e(tr("ui.settings.time_format"))}">${["hours", "days"].map((f) =>
            `<option value="${f}" ${settings.time_format === f ? "selected" : ""}>${e(tr(`ui.settings.time_format.${f}`))}</option>`).join("")}</select></div>
        ${toggleHtml("import_auto", tr("ui.settings.import_auto"), tr("ui.settings.import_auto.hint"))}
      </section>
      <section class="card"><div class="card-head"><h2>${e(tr("ui.settings.instances"))}</h2>
        <p class="hint">${e(tr("ui.settings.instances.hint"))}</p></div>
        ${inst}
        <div class="row"><button type="button" class="btn primary" data-action="add-instance">${e(tr("ui.settings.instances.add"))}</button></div>
      </section>
      <section class="card"><div class="card-head"><h2>${e(tr("ui.settings.aliases"))}</h2>
        <p class="hint">${e(tr("ui.settings.aliases.hint"))}</p></div>
        ${aliasesHtml("servers")}${aliasesHtml("worlds")}
      </section>
      ${planHtml()}
      <p class="error-text" id="settings-error" hidden></p>`;
  }

  let plan = null;
  /* Licence : visible seulement quand les paliers sont activés (features.PAID_ENABLED) ; sinon tout est gratuit. */
  function planHtml() {
    if (!plan || !plan.paid_enabled) return "";
    const list = plan.features.filter((f) => f.tier !== "free").map((f) =>
      `<li>${e(tr(`ui.feat.${f.name}`))}${f.available ? "" : ` <span class="tag">${e(tr("ui.plan.locked"))}</span>`}</li>`).join("");
    return `<section class="card"><div class="card-head"><h2>${e(tr("ui.plan.title"))}</h2>
      <p class="hint">${e(tr("ui.plan.hint"))}</p></div>
      <p><strong>${e(tr("ui.plan.current", { tier: tr(`ui.plan.tier.${plan.tier}`) }))}</strong></p>
      <ul class="priv-list">${list}</ul>
      <form class="row" data-license-form>
        <input type="text" name="token" placeholder="${e(tr("ui.plan.paste"))}" autocomplete="off" spellcheck="false">
        <button type="submit" class="btn primary">${e(tr("ui.plan.apply"))}</button>
        ${plan.tier !== "free" ? `<button type="button" class="btn" data-action="license-remove">${e(tr("ui.plan.remove"))}</button>` : ""}
      </form></section>`;
  }

  async function settingsCall(promise) {
    const res = await promise;
    if (res && res.error) { const el = q("settings-error"); if (el) { el.textContent = res.error; el.hidden = false; } }
    if (res && res.settings) settings = res.settings;
    return res;
  }

  async function reloadStrings() {
    const s = await api().strings();
    T = s.t;
    document.documentElement.lang = s.lang;
    renderTabs();
  }

  function initSettings() {
    const pane = q("pane-settings");
    pane.addEventListener("change", async (ev) => {
      const el = ev.target;
      if (el.id === "setting-language") {
        await settingsCall(api().set_setting("language", el.value));
        await reloadStrings();
        renderSettings();
      } else if (el.id === "setting-time-format") {
        await settingsCall(api().set_setting("time_format", el.value));
        renderSettings();
      } else if (el.id === "setting-afk") {
        await settingsCall(api().set_setting("afk_minutes", Number(el.value)));
        window.statsDefaultsChanged = true;
        renderSettings();
      } else if (el.dataset.setting) {
        await settingsCall(api().set_setting(el.dataset.setting, el.checked));
        if (el.dataset.setting === "include_afk") window.statsDefaultsChanged = true;
        renderSettings();
      }
    });
    pane.addEventListener("click", async (ev) => {
      const b = ev.target.closest("button");
      if (!b) return;
      if (b.dataset.action === "license-remove") { plan = await api().set_license(""); renderSettings(); }
      else if (b.dataset.action === "add-instance") await openDialog(null, renderSettings);
      else if (b.dataset.instanceRemove) { await settingsCall(api().remove_instance(b.dataset.instanceRemove)); renderSettings(); }
      else if (b.dataset.aliasRemove) { await settingsCall(api().remove_alias(b.dataset.aliasRemove, b.dataset.src)); renderSettings(); }
    });
    pane.addEventListener("submit", async (ev) => {
      const lf = ev.target.closest("[data-license-form]");
      if (lf) {
        ev.preventDefault();
        const res = await api().set_license(lf.token.value);
        if (res.code || res.error) { const el = q("settings-error"); if (el) { el.textContent = res.code ? tr(`ui.plan.err.${res.code}`) : res.error; el.hidden = false; } }
        else { plan = res; renderSettings(); }
        return;
      }
      const f = ev.target.closest("[data-alias-add]");
      if (!f) return;
      ev.preventDefault();
      await settingsCall(api().set_alias(f.dataset.aliasAdd, f.src.value, f.dst.value));
      renderSettings();
    });
  }

  /* --- Assistant de premier lancement ---------------------------------------------------- */
  const WIZ_STEPS = 3;
  let wiz = null;   // { step, instances, showOld, preview, importing, imported, settings, error }
  const fmtDur = (sec) => { const m = Math.round(sec / 60); return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}` : `${m} min`; };
  const fmtDay = (ts) => new Date(ts * 1000).toLocaleDateString(document.documentElement.lang || undefined);

  function wizBody() {
    const w = wiz;
    if (w.step === 0) {
      const stale = w.instances.filter((i) => i.stale);
      const shown = w.showOld ? w.instances : w.instances.filter((i) => !i.stale);
      const when = (i) => i.last_active ? tr("ui.wiz.instances.last", { date: fmtDay(i.last_active) }) : tr("ui.wiz.instances.never");
      const list = w.instances.length
        ? `<ul class="inst-list">${shown.map((i) => `<li><span>${e(i.name)} <span class="hint">· ${e(i.launcher)}</span></span><span class="hint">${e(when(i))}</span></li>`).join("")}</ul>
           ${stale.length && !w.showOld ? `<button type="button" class="link" data-wiz="show-old">${e(tr("ui.wiz.instances.show_old", { n: stale.length }))}</button>` : ""}`
        : `<p class="hint">${e(tr("ui.wiz.instances.none"))}</p>`;
      const langs = ["auto", "fr", "en"].map((l) =>
        `<option value="${l}" ${w.settings.language === l ? "selected" : ""}>${e(tr(`ui.settings.lang.${l}`))}</option>`).join("");
      return `<img class="brand-mark" src="brand-mark.svg" alt="" width="64" height="64">
        <h2 id="wiz-title">${e(tr("ui.wiz.welcome.title"))}</h2><p>${e(tr("ui.wiz.welcome.body"))}</p>
        <p>${e(tr("ui.wiz.trust"))}</p>
        <div class="setting"><div class="setting-label">${e(tr("ui.settings.language"))}</div>
          <select id="wiz-language" aria-label="${e(tr("ui.settings.language"))}">${langs}</select></div>
        <h3>${e(tr("ui.wiz.instances.title"))}</h3>${list}
        <div class="row"><button type="button" class="btn" data-wiz="add">${e(tr("ui.wiz.instances.add"))}</button></div>
        <p class="hint legal">${e(tr("ui.legal"))}</p>`;
    }
    if (w.step === 1) {
      let inner;
      const p = w.preview;
      const m = w.mig;
      const migOpen = m && (m.can_run || m.running) && !m.done && !w.migSkipped && w.migDone == null;
      if (migOpen) {
        const errMsg = w.migError ? (w.migError.code === "other" ? tr("ui.mig.err.other", { error: w.migError.error || "" }) : tr(`ui.mig.err.${w.migError.code}`)) : "";
        return `<h2 id="wiz-title">${e(tr("ui.mig.title"))}</h2>
          <p>${e(tr("ui.mig.body", { sessions: m.sessions, first: fmtDay(m.first), last: fmtDay(m.last) }))}</p>
          ${m.running ? `<p class="error-text">${e(tr("ui.mig.running"))}</p>` : ""}
          ${errMsg ? `<p class="error-text">${e(errMsg)}</p>` : ""}
          <div class="row">${m.running
            ? `<button type="button" class="btn primary" data-wiz="mig-retry">${e(tr("ui.mig.retry"))}</button>`
            : `<button type="button" class="btn primary" data-wiz="mig-do" ${w.migBusy ? "disabled" : ""}>${e(tr("ui.mig.do"))}</button>`}
            <button type="button" class="btn" data-wiz="mig-skip">${e(tr("ui.mig.skip"))}</button></div>`;
      }
      if (w.migDone != null) inner = `<p><strong>${e(tr("ui.mig.done", { sessions: w.migDone }))}</strong></p>`;
      else if (w.importing) inner = `<p>${e(tr("ui.wiz.import.running"))}</p>`;
      else if (w.imported != null) inner = `<p><strong>${e(tr("ui.wiz.import.done", { n: w.imported }))}</strong></p>`;
      else if (!p) inner = `<p class="hint">${e(tr("ui.wiz.import.scanning"))}</p>`;
      else if (p.error) inner = `<p class="error-text">${e(tr("ui.wiz.error", { error: p.error }))}</p>`;
      else if (!p.sessions) inner = `<p class="hint">${e(tr("ui.wiz.import.nothing"))}</p>`;
      else inner = `<p><strong>${e(tr("ui.wiz.import.summary", { sessions: p.sessions, first: fmtDay(p.first), last: fmtDay(p.last), play: fmtDur(p.play) }))}</strong></p>
        <ul class="inst-list">${p.instances.map((i) => `<li><span>${e(i.name)}</span><span class="hint">${e(tr("ui.wiz.import.sessions", { n: i.sessions }))} · ${e(fmtDur(i.play))}</span></li>`).join("")}</ul>
        <p class="hint">${e(tr("ui.wiz.import.afk_note"))}</p>
        <div class="row"><button type="button" class="btn primary" data-wiz="import">${e(tr("ui.wiz.import.do"))}</button></div>`;
      return `<h2 id="wiz-title">${e(tr("ui.wiz.import.title"))}</h2><p>${e(tr("ui.wiz.import.body"))}</p>${inner}
        ${w.error ? `<p class="error-text">${e(tr("ui.wiz.error", { error: w.error }))}</p>` : ""}`;
    }
    const s = w.settings;
    const tg = (key, label, hint) => `<div class="setting"><div><div class="setting-label">${e(label)}</div><p class="hint">${e(hint)}</p></div>
      <label class="toggle"><input type="checkbox" data-wiz-setting="${key}" ${s[key] ? "checked" : ""}>
      <span class="track" aria-hidden="true"></span><span class="sr">${e(label)}</span></label></div>`;
    return `<h2 id="wiz-title">${e(tr("ui.wiz.options.title"))}</h2><p>${e(tr("ui.wiz.options.body"))}</p>
      ${tg("autostart", tr("ui.settings.autostart"), tr("ui.settings.autostart.hint"))}
      ${tg("include_afk", tr("ui.settings.include_afk"), tr("ui.settings.include_afk.hint", { n: s.afk_minutes }))}
      <p class="hint">${e(tr("ui.wiz.done.hint"))}</p>`;
  }

  function renderWizard() {
    const root = q("wizard-root");
    if (!wiz) { root.innerHTML = ""; return; }
    const last = wiz.step === WIZ_STEPS - 1;
    root.innerHTML = `<div class="overlay"><div class="dialog wizard" role="dialog" aria-modal="true" aria-labelledby="wiz-title">
      <p class="step">${e(tr("ui.wiz.step", { n: wiz.step + 1, total: WIZ_STEPS }))}</p>
      ${wizBody()}
      <div class="row end">
        ${wiz.step > 0 ? `<button type="button" class="btn" data-wiz="back">${e(tr("ui.wiz.back"))}</button>` : ""}
        <button type="button" class="btn primary" data-wiz="${last ? "finish" : "next"}" ${wiz.importing ? "disabled" : ""}>${e(tr(last ? "ui.wiz.finish" : wiz.step === 1 && wiz.imported == null && wiz.preview && wiz.preview.sessions ? "ui.wiz.import.skip" : "ui.wiz.next"))}</button>
      </div></div></div>`;
  }

  async function wizGoto(step) {
    wiz.step = step;
    renderWizard();
    if (step === 1 && wiz.mig === undefined) {
      try { wiz.mig = await api().migration_status(); } catch (err) { wiz.mig = null; }
      if (wiz && wiz.step === 1) renderWizard();
    }
    if (step === 1 && !wiz.preview && !wiz.importing) {
      try { wiz.preview = await api().onboarding_preview(); } catch (err) { wiz.preview = { error: String(err) }; }
      if (wiz && wiz.step === 1) renderWizard();
    }
  }

  async function wizClick(b) {
    const a = b.dataset.wiz;
    if (a === "next") await wizGoto(wiz.step + 1);
    else if (a === "back") await wizGoto(wiz.step - 1);
    else if (a === "add") await openDialog(null, async () => { wiz.instances = await api().onboarding_instances(); wiz.preview = null; renderWizard(); });
    else if (a === "show-old") { wiz.showOld = true; renderWizard(); }
    else if (a === "mig-skip") { wiz.migSkipped = true; renderWizard(); }
    else if (a === "mig-retry") { wiz.mig = await api().migration_status(); renderWizard(); }
    else if (a === "mig-do") {
      wiz.migBusy = true; wiz.migError = null; renderWizard();
      const res = await api().migration_run();
      wiz.migBusy = false;
      if (res.code) { wiz.migError = res; wiz.mig = await api().migration_status(); }
      else { wiz.migDone = res.sessions; wiz.preview = null; wiz.instances = await api().onboarding_instances();
             wiz.preview = await api().onboarding_preview(); }
      renderWizard();
    } else if (a === "import") {
      wiz.importing = true; wiz.error = null; renderWizard();
      const res = await api().onboarding_import();
      wiz.importing = false;
      if (res.error) wiz.error = res.error; else wiz.imported = res.added;
      renderWizard();
    } else if (a === "finish") {
      await api().onboarding_finish();
      wiz = null; renderWizard();
      window.statsDefaultsChanged = true;
      showTab("home");
    }
  }

  async function startWizard() {
    wiz = { step: 0, instances: await api().onboarding_instances(), preview: null, importing: false, imported: null,
            settings: await api().get_settings(), error: null };
    renderWizard();
    q("wizard-root").addEventListener("click", (ev) => { const b = ev.target.closest("[data-wiz]"); if (b && wiz) wizClick(b); });
    q("wizard-root").addEventListener("change", async (ev) => {
      if (ev.target.id === "wiz-language" && wiz) {
        const res = await api().set_setting("language", ev.target.value);
        if (res.settings) wiz.settings = res.settings;
        await reloadStrings();
        renderWizard();
        return;
      }
      const k = ev.target.dataset.wizSetting;
      if (!k || !wiz) return;
      const res = await api().set_setting(k, ev.target.checked);
      if (res.settings) wiz.settings = res.settings;
    });
  }

  /* --- Ce que l'appli lit ------------------------------------------------------------------ */
  const PRIV_READS = ["processes", "windows", "logs", "launcher", "network", "worlds", "servers", "registry", "input"];
  const PRIV_NEVER = ["cmdline", "account", "chat", "send", "touch"];
  async function renderPrivacy() {
    let a = {};
    try { a = await api().about(); } catch (err) { /* vide */ }
    const li = (kind, id) => `<li>${e(tr(`ui.priv.${kind}.${id}`))}</li>`;
    q("pane-privacy").innerHTML = `<section class="card">
      <div class="card-head"><h1>${e(tr("ui.priv.title"))}</h1><p class="sub">${e(tr("ui.priv.lead"))}</p></div>
      <h2>${e(tr("ui.priv.reads"))}</h2><ul class="priv-list">${PRIV_READS.map((i) => li("read", i)).join("")}</ul>
      <h2>${e(tr("ui.priv.never"))}</h2><ul class="priv-list never">${PRIV_NEVER.map((i) => li("never", i)).join("")}</ul>
      <h2>${e(tr("ui.priv.stored"))}</h2><p>${e(tr("ui.priv.stored.body", { config: a.config_dir || "", data: a.data_dir || "" }))}</p>
      <h2>${e(tr("ui.priv.network"))}</h2><p>${e(tr("ui.priv.network.body"))}</p></section>`;
  }

  /* --- À propos ------------------------------------------------------------------------- */
  async function renderAbout() {
    let a = {};
    try { a = await api().about(); } catch (err) { /* vide */ }
    q("pane-about").innerHTML = `<section class="card">
      <div class="card-head"><h1><img class="brand-logo brand-light" src="brand-logo-light.svg" alt="${e(a.name || "Grindmeter")}">
        <img class="brand-logo brand-dark" src="brand-logo-dark.svg" alt="${e(a.name || "Grindmeter")}"></h1>
        <p class="sub">${e(tr("ui.about.privacy"))}</p></div>
      <dl class="about">
        <dt>${e(tr("ui.about.version"))}</dt><dd>${e(a.version)}</dd>
        ${a.publisher ? `<dt>${e(tr("ui.about.publisher"))}</dt><dd>${e(a.publisher)}</dd>` : ""}
        ${a.contact ? `<dt>${e(tr("ui.about.contact"))}</dt><dd>${e(a.contact)}</dd>` : ""}
        <dt>${e(tr("ui.about.data"))}</dt><dd><code>${e(a.data_dir)}</code></dd>
        <dt>${e(tr("ui.about.log"))}</dt><dd><code>${e(a.log)}</code>
          <button type="button" class="btn small" data-action="open-log">${e(tr("ui.about.open_log"))}</button></dd>
      </dl>
      <p class="hint legal">${e(tr("ui.legal"))}</p></section>`;
  }

  /* --- démarrage ------------------------------------------------------------------------ */
  /* --- Export CSV (Stats) : la page n'envoie que les filtres, Python ouvre « Enregistrer sous » ------------ */
  function initExport() {
    const btn = q("export-csv"), status = q("export-status");
    if (!btn || typeof api().export_csv !== "function") return;
    btn.hidden = false;
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      status.textContent = "";
      try {
        const query = typeof window.apiQuery === "function" ? Object.fromEntries(new URLSearchParams(window.apiQuery())) : {};
        const res = await api().export_csv(query);
        if (res.error) status.textContent = res.error;
        else if (!res.cancelled) status.textContent = tr("ui.stats.export.done", { rows: res.rows, file: res.file });
      } catch (err) { status.textContent = tr("ui.stats.export.failed", { error: String(err) }); }
      finally { btn.disabled = false; }
    });
  }

  let started = false;
  async function init() {
    if (started) return;      // `pywebviewready` ET le test immédiat peuvent tous deux appeler init()
    started = true;
    const s = await api().strings();
    T = s.t;
    document.documentElement.lang = s.lang;
    document.body.classList.add("app");
    q("tabs").hidden = false;
    q("tabs").addEventListener("click", (ev) => { const b = ev.target.closest("[data-tab]"); if (b) showTab(b.dataset.tab); });
    q("dialog-root").addEventListener("click", (ev) => {
      const l = ev.target.closest("[data-launcher]");
      if (l) { api().open_launcher_folder(l.dataset.launcher); return; }
      const sg = ev.target.closest("[data-suggest]");
      if (sg) { dialog.choice = sg.dataset.suggest; onDialogAction("confirm"); return; }
      const b = ev.target.closest("[data-action]");
      if (b) onDialogAction(b.dataset.action);
    });
    q("pane-home").addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-action]");
      if (b) onAction(b);
    });
    initSettings();
    initExport();
    q("pane-home").addEventListener("change", async (ev) => {
      if (ev.target.id === "tracking-toggle") { state = await api().set_tracking(ev.target.checked); renderHome(); }
    });
    q("pane-about").addEventListener("click", (ev) => { if (ev.target.closest("[data-action=open-log]")) api().open_log(); });
    showTab("home");
    try { if (await api().onboarding_needed()) await startWizard(); } catch (err) { console.error(err); }
    setInterval(() => { if (!document.hidden && tab === "home") refresh(); }, 2000);
  }

  window.addEventListener("pywebviewready", () => { init().catch((err) => console.error(err)); });
  if (window.pywebview && window.pywebview.api && window.pywebview.api.strings) init().catch((err) => console.error(err));
})();
