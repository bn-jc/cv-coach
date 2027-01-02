"use strict";
(() => {
  const log = document.getElementById("log");
  const form = document.getElementById("composer");
  const input = document.getElementById("input");
  const send = document.getElementById("send");
  const chips = document.getElementById("chips");
  const HISTORY_KEY = "cvc_history";
  const START = [{ label: "Tenho uma vaga", send: "1" }, { label: "Criar CV sem vaga", send: "2" },
                 { label: "Motorista, pedreiro, doméstica…", send: "6" }];
  const RETRY_LABEL = "Tentar de novo";
  let busy = false;
  let lastSent = null;
  let pickSend = null;   // while options show and some are ticked: sends ticks + typed text

  // ---- rendering (WhatsApp-style *bold* and links, everything else escaped) ----
  const escape = (s) => s.replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function format(text) {
    // WhatsApp-style indents before links wrap badly on narrow screens.
    return escape(text.replace(/^[ \t]+/gm, ""))
      .replace(/\*([^*\n]+)\*/g, "<strong>$1</strong>")
      .replace(/https?:\/\/[^\s<]+[^\s<.,;:!?)]/g,
        (u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`);
  }

  function scrollDown() { log.scrollTop = log.scrollHeight; }
  // Long option lists take the space: never scroll past the start of the question.
  function keepQuestionInView() {
    const q = [...log.querySelectorAll(".msg.bot")].pop();
    if (!q) return;
    const above = q.getBoundingClientRect().top - log.getBoundingClientRect().top;
    if (above < 8) log.scrollTop += above - 8;
  }

  function addBubble(who, html) {
    const div = document.createElement("div");
    div.className = `msg ${who}`;
    div.innerHTML = html;
    log.appendChild(div);
    scrollDown();
    return div;
  }

  // Long messages (the CV draft) start folded, with "Ver tudo" to open them.
  function makeFoldable(div) {
    const body = document.createElement("div");
    body.className = "fold-body";
    body.innerHTML = div.innerHTML;
    div.innerHTML = "";
    div.appendChild(body);
    div.classList.add("folded");
    if (body.scrollHeight <= body.clientHeight + 8) { // short enough: nothing to fold
      div.classList.remove("folded");
      return;
    }
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "fold-toggle";
    toggle.textContent = "Ver tudo";
    toggle.setAttribute("aria-expanded", "false");
    toggle.addEventListener("click", () => {
      const open = div.classList.toggle("folded") === false;
      toggle.textContent = open ? "Ver menos" : "Ver tudo";
      toggle.setAttribute("aria-expanded", String(open));
      if (!open) div.scrollIntoView({ block: "nearest" });
    });
    div.appendChild(toggle);
  }

  function render(item) {
    if (item.type === "document") {
      return addBubble("bot", `<a class="doc" href="${escape(item.url)}" download>⬇ ${escape(item.filename)}</a>`);
    }
    const div = addBubble(item.who || "bot", format(item.body));
    if (item.fold) makeFoldable(div);
    return div;
  }

  // ---- "O seu CV até agora": the CV filling in as they answer (website only) ----
  const previewBox = document.getElementById("preview");
  const previewBody = document.getElementById("preview-body");
  const previewTitle = document.getElementById("preview-title");
  const PREVIEW_KEY = "cvc_preview";
  function showPreview(p) {
    try {
      if (p) sessionStorage.setItem(PREVIEW_KEY, JSON.stringify(p)); else sessionStorage.removeItem(PREVIEW_KEY);
    } catch { /* ignore */ }
    if (!p) { previewBox.hidden = true; return; }
    const parts = [];
    if (p.name) parts.push("nome");
    if (p.contact) parts.push("contacto");
    for (const s of p.sections) {
      parts.push(s.title === "Competências" && s.lines.length > 1
        ? `${s.lines.length} competências` : s.title.toLowerCase());
    }
    const shown = parts.length > 3 ? `${parts.slice(0, 3).join(", ")}…` : parts.join(", ");
    previewTitle.textContent = `O seu CV até agora: ${shown}`;
    previewBody.innerHTML = "";
    const line = (cls, txt) => {
      const el = document.createElement("p");
      el.className = cls;
      el.textContent = txt;
      previewBody.appendChild(el);
    };
    if (p.name) line("pv-name", p.name);
    if (p.contact) line("pv-muted", p.contact);
    if (p.job) line("pv-muted", `Para a vaga: ${p.job}`);
    for (const s of p.sections) {
      line("pv-title", s.title);
      for (const l of s.lines) line("pv-line", l);
    }
    line("pv-note", "São as suas palavras: o texto fica arrumado no CV final.");
    previewBox.hidden = false;
  }

  // ---- history in this tab only, so a reload keeps the conversation visible ----
  function loadHistory() {
    try { return JSON.parse(sessionStorage.getItem(HISTORY_KEY)) || []; } catch { return []; }
  }
  function saveHistory(items) {
    try { sessionStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(-60))); } catch { /* ignore */ }
  }
  function clearHistory() {
    try { sessionStorage.removeItem(HISTORY_KEY); } catch { /* ignore */ }
  }
  let history = loadHistory();
  function remember(item) {
    // PDF links expire and failed requests are not worth restoring.
    if (item.type === "document" || item.retry) return;
    history.push(item);
    saveHistory(history);
  }

  // ---- quick replies: the server says which buttons go with each message ----
  const LONG_LIST = 6;
  function showButtons(buttons, retryText, pick, pickExtra, pickJoin, pickSingle) {
    chips.innerHTML = "";
    input.oninput = null;
    pickSend = null;
    // While options show, the box says they can be tapped (several, or one).
    input.placeholder = !(pick && pick.length) ? "Escreva aqui…"
      : pickSingle ? "Toque numa e/ou escreva…" : "Toque em várias e/ou escreva…";
    const refresh = pick && pick.length ? showPicks(pick, pickExtra, pickJoin, pickSingle) : null;
    const all = [];
    if (retryText) all.push({ label: RETRY_LABEL, send: retryText, retry: true });
    for (const b of buttons || []) all.push(b);
    // A long list (the 14 practical jobs) scrolls in its own box, like the
    // tick list, so the question above stays in view on a small phone.
    let box = chips;
    if (all.length > LONG_LIST) {
      box = document.createElement("div");
      box.className = "pick-list";
      chips.appendChild(box);
    }
    for (const b of all) {
      const el = document.createElement("button");
      el.type = "button";
      el.className = b.retry ? "chip chip-retry" : b.primary ? "chip chip-plain chip-primary" : "chip chip-plain";
      el.textContent = b.label;
      // Show the button's label in the chat; send its command.
      el.addEventListener("click", () => sendText(b.send, { retry: !!b.retry, shown: b.label }));
      box.appendChild(el);
    }
    if (refresh) refresh();
    // The buttons take height from the chat: scroll again so the end of the
    // last message isn't hidden behind them; but never past the start of the
    // question (long option lists on a small phone).
    scrollDown();
    keepQuestionInView();
  }

  // Several choices at once ("which of these skills do you have?"): each chip
  // toggles, Confirmar sends the numbers ("2 4") and shows the labels.
  function showPicks(pick, pickExtra, pickJoin, pickSingle) {
    const chosen = new Set();
    const confirm = document.createElement("button");
    confirm.type = "button";
    confirm.className = "chip chip-confirm";
    confirm.disabled = true;
    if (pickExtra) input.oninput = () => update();
    const update = () => {
      confirm.disabled = chosen.size === 0 && !(pickExtra && input.value.trim());
      confirm.textContent = chosen.size ? `Confirmar (${chosen.size})` : "Confirmar";
      // "Nenhuma" while something is ticked would throw the ticks away
      for (const b of chips.querySelectorAll(".chip-plain")) b.hidden = chosen.size > 0;
    };
    // The options scroll inside their own box, so on a small phone the
    // question stays in view and Confirmar is always reachable below.
    const list = document.createElement("div");
    list.className = "pick-list";
    list.setAttribute("role", "group");   // named after the question, for screen readers
    const q = [...log.querySelectorAll(".msg.bot")].pop();
    const lines = q ? q.innerText.split("\n").filter(Boolean) : [];
    const qText = lines.find((l) => l.includes("?")) || lines[0] || "";
    list.setAttribute("aria-label", (qText.slice(0, 100) || "Opções")
      + (pickSingle ? " (escolha uma)" : " (pode escolher várias)"));
    chips.appendChild(list);
    let group = null;
    let box = list;
    for (const p of pick) {
      if (p.group && p.group !== group) {       // a labelled group of two or more
        group = p.group;
        box = document.createElement("div");
        box.className = "pick-group";
        box.setAttribute("role", "group");
        const h = document.createElement("p");
        h.className = "chip-group";
        h.id = `grp-${list.childElementCount}`;
        h.textContent = group;
        box.setAttribute("aria-labelledby", h.id);
        box.appendChild(h);
        list.appendChild(box);
      } else if (!p.group) { group = null; box = list; }
      const el = document.createElement("button");
      el.type = "button";
      el.className = "chip chip-pick";
      if (p.on) chosen.add(p);                  // ticked before: they came back to change it
      el.setAttribute("aria-pressed", String(chosen.has(p)));
      el.textContent = p.label;
      if (p.tag) {                              // "essencial", "importante", "útil", "vantagem"
        const tag = document.createElement("span");
        tag.className = `chip-tag tag-${p.tag.normalize("NFD").replace(/[^a-z]/g, "")}`;
        tag.textContent = p.tag;
        el.append(" ", tag);
      }
      el.addEventListener("click", () => {
        if (chosen.has(p)) chosen.delete(p);
        else {
          if (pickSingle) {                       // one only: the new one replaces the old
            chosen.clear();
            for (const b of list.querySelectorAll(".chip-pick")) b.setAttribute("aria-pressed", "false");
          }
          chosen.add(p);
        }
        el.setAttribute("aria-pressed", String(chosen.has(p)));
        update();
      });
      box.appendChild(el);
    }
    const send = () => {
      const picked = pick.filter((p) => chosen.has(p));
      // Their own, typed in the box first ("passo a ferro fatos"), goes along.
      const own = pickExtra ? input.value.trim() : "";
      if (own) { input.value = ""; autosize(); }
      const nums = picked.map((p) => p.send).join(pickJoin || " ");
      const labels = picked.map((p) => p.shown || p.label);
      // What they typed comes first ("84 123 4567, Maputo"), then the ticks.
      const joined = own && nums ? (pickJoin === ", " ? `${own}, ${nums}` : `${nums}, ${own}`) : own || nums;
      const shownParts = pickJoin === ", " ? [...(own ? [own] : []), ...labels] : [...labels, ...(own ? [own] : [])];
      sendText(joined, { shown: shownParts.join(", ") });
    };
    confirm.addEventListener("click", send);
    // The arrow and Enter send the ticks too, not just the box (they used to be lost).
    pickSend = () => (chosen.size ? (send(), true) : false);
    chips.appendChild(confirm);
    update();
    return update;
  }

  // ---- sending ----
  async function sendText(text, opts = {}) {
    text = (text || "").trim();
    if (!text || busy) return;
    busy = true;
    send.disabled = true;
    chips.innerHTML = "";
    previewBox.open = false;                    // the next question must be in view
    if (opts.retry) {
      // Drop the error bubble; the student's message is already on screen.
      const last = log.lastElementChild;
      if (last && last.classList.contains("failed")) last.remove();
    } else {
      const mine = { who: "me", body: opts.shown || text };
      render(mine);
      remember(mine);
    }
    lastSent = text;
    const typing = addBubble("bot typing", "a escrever…");

    let replies;
    try {
      const res = await fetch("/api/message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ text }),
      });
      const data = await res.json().catch(() => ({}));
      replies = data.replies || [{
        type: "text", retry: res.status !== 422,
        body: res.status === 422 ? "Mensagem longa demais." : "Ocorreu um erro. Tente de novo.",
      }];
    } catch {
      replies = [{ type: "text", retry: true, body: "Sem ligação. Verifique a internet e tente de novo." }];
    }
    typing.remove();

    const deleted = replies.some((r) => r.type === "text" && /dados foram apagados/.test(r.body));
    if (deleted) { clearHistory(); history = []; log.innerHTML = ""; showPreview(null); }
    showPreview(replies.find((r) => r.type === "preview") || null);
    const status = replies.find((r) => r.type === "status");
    if (status) setStatus(status);
    replies = replies.filter((r) => r.type !== "preview" && r.type !== "status");
    for (const r of replies) {
      const div = render(r);
      if (r.retry) div.classList.add("failed");
      if (!deleted) remember(r);
    }
    const last = [...replies].reverse().find((r) => r.type === "text") || {};
    showButtons(last.buttons, last.retry ? lastSent : null, last.pick, last.pick_extra, last.pick_join, last.pick_single);

    busy = false;
    send.disabled = false;
    // Back to the text box only if they were typing: after a button tap,
    // focusing it would open the phone keyboard over the next buttons.
    if (opts.typed) input.focus();
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (pickSend && pickSend()) return;
    const text = input.value;
    input.value = "";
    autosize();
    sendText(text, { typed: true });
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      form.requestSubmit();
    }
  });
  function autosize() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 160) + "px";
  }
  input.addEventListener("input", autosize);

  // ---- Opções: clean the chat, start again, get the CV files, delete ----
  const optsBtn = document.getElementById("opts-btn");
  const opts = document.getElementById("opts");
  const confirmBox = document.getElementById("opts-confirm");
  const confirmText = document.getElementById("opts-confirm-text");
  const confirmYes = document.getElementById("opts-yes");
  const HAS_CV_KEY = "cvc_has_cv";
  let inProgress = true;              // until the server says: warn before Recomeçar
  const DOWNLOAD = { label: "Descarregar o meu CV", send: "descarregar o meu cv" };
  const items = () => [...opts.querySelectorAll('[role="menuitem"]:not([hidden])')];
  let onConfirm = null;
  const hasCv = () => !opts.querySelector('[data-act="download"]').hidden;

  function setStatus(s) {
    try { sessionStorage.setItem(HAS_CV_KEY, s.has_cv ? "1" : ""); } catch { /* ignore */ }
    opts.querySelector('[data-act="download"]').hidden = !s.has_cv;
    if ("busy" in s) inProgress = !!s.busy;
  }
  function openOpts() {
    confirmBox.hidden = true;
    opts.hidden = false;
    optsBtn.setAttribute("aria-expanded", "true");
    items()[0].focus();
  }
  function closeOpts(back = true) {
    opts.hidden = true;
    optsBtn.setAttribute("aria-expanded", "false");
    if (back) optsBtn.focus();
  }
  function ask(question, yes, then) {          // a second tap before anything is lost
    confirmText.textContent = question;
    confirmYes.textContent = yes;
    onConfirm = then;
    confirmBox.hidden = false;
    confirmYes.focus();
  }
  function clearScreen() {
    log.innerHTML = "";
    history = [];
    clearHistory();
    showPreview(null);
    chips.innerHTML = "";
  }
  function note(text) {                         // a quiet line, not kept in the history
    const div = document.createElement("div");
    div.className = "msg note";
    div.textContent = text;
    log.appendChild(div);
  }
  const actions = {
    menu: () => sendText("menu", { shown: "Menu" }),
    download: () => sendText("descarregar o meu cv", { shown: "Descarregar o meu CV" }),
    delete: () => sendText("apagar os meus dados", { shown: "Apagar os meus dados" }),
    clear: () => {
      // Keep the last question and its buttons, so they can carry on.
      const last = [...history].reverse().find((h) => h.who !== "me");
      clearScreen();
      note(hasCv() ? "Conversa limpa. O seu CV continua guardado." : "Conversa limpa. As suas respostas continuam guardadas.");
      if (last) { render(last); remember(last); }
      showButtons(last ? last.buttons : START, null, last && last.pick, last && last.pick_extra, last && last.pick_join, last && last.pick_single);
    },
    restart: () => {
      const go = () => { clearScreen(); sendText("recomeçar", { shown: "Recomeçar" }); };
      if (!inProgress) { closeOpts(false); go(); return; }   // nothing would be lost
      ask(hasCv() ? "O que está a meio perde-se. O CV pronto fica." : "O que está a meio perde-se.", "Recomeçar", go);
    },
  };
  optsBtn.addEventListener("click", () => (opts.hidden ? openOpts() : closeOpts()));
  opts.addEventListener("click", (e) => {
    const item = e.target.closest('[role="menuitem"]');
    if (!item || busy) return;
    const act = item.dataset.act;
    if (act === "restart") { actions.restart(); return; }
    closeOpts(false);
    actions[act]();
  });
  confirmYes.addEventListener("click", () => { closeOpts(false); if (onConfirm) onConfirm(); });
  document.getElementById("opts-no").addEventListener("click", () => closeOpts());
  opts.addEventListener("keydown", (e) => {
    const list = items();
    const i = list.indexOf(document.activeElement);
    if (e.key === "Escape") { e.preventDefault(); closeOpts(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); list[(i + 1) % list.length].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); list[(i - 1 + list.length) % list.length].focus(); }
    else if (e.key === "Home") { e.preventDefault(); list[0].focus(); }
    else if (e.key === "End") { e.preventDefault(); list[list.length - 1].focus(); }
  });
  document.addEventListener("click", (e) => {
    if (!opts.hidden && !opts.contains(e.target) && !optsBtn.contains(e.target)) closeOpts(false);
  });
  opts.addEventListener("focusout", (e) => {         // Tab out of the panel closes it
    if (e.relatedTarget && !opts.contains(e.relatedTarget) && e.relatedTarget !== optsBtn) closeOpts(false);
  });
  try { setStatus({ has_cv: sessionStorage.getItem(HAS_CV_KEY) === "1" }); } catch { /* ignore */ }
  // Ask on load too: a return visit in a new tab knows nothing yet.
  fetch("/api/status", { credentials: "same-origin" }).then((r) => r.json()).then((s) => {
    setStatus(s);
    if (s.has_cv && !history.length && !busy) showButtons([...START, DOWNLOAD]);   // welcome screen
  }).catch(() => { /* the panel still works from the stored copy */ });

  // ---- start ----
  if (history.length) {
    history.forEach(render);
    try { showPreview(JSON.parse(sessionStorage.getItem(PREVIEW_KEY))); } catch { /* ignore */ }
    const last = [...history].reverse().find((h) => h.who !== "me");
    showButtons(last && last.buttons, null, last && last.pick, last && last.pick_extra, last && last.pick_join, last && last.pick_single);
  } else {
    const hello = document.body.dataset.hello || "Olá!";
    const start = new URLSearchParams(location.search);
    const from = start.has("vaga") ? START[0] : start.has("sem-vaga") ? START[1] : start.has("oficio") ? START[2] : null;
    if (from) {                                         // a landing page button: as if tapped here
      window.history.replaceState(null, "", location.pathname);
      sendText(from.send, { shown: from.label });
    } else {
      render({ type: "text", body: `${hello} Tem o anúncio de uma vaga ou estágio? Cole-o aqui e eu faço-lhe perguntas sobre o que pede e escrevo o CV para essa vaga.\n\nSem vaga? Toque em *Criar CV sem vaga*. Para motorista, pedreiro, doméstica e mais 12 ofícios, o CV já está escrito.` });
      showButtons(START);
    }
  }
})();
