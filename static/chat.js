"use strict";
(() => {
  const log = document.getElementById("log");
  const form = document.getElementById("composer");
  const input = document.getElementById("input");
  const send = document.getElementById("send");
  const chips = document.getElementById("chips");
  const HISTORY_KEY = "cvc_history";
  let busy = false;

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

  function addBubble(who, html) {
    const div = document.createElement("div");
    div.className = `msg ${who}`;
    div.innerHTML = html;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    return div;
  }

  function render(item) {
    if (item.type === "document") {
      addBubble("bot", `<a class="doc" href="${escape(item.url)}" download>⬇ ${escape(item.filename)}</a>`);
    } else {
      addBubble(item.who || "bot", format(item.body));
    }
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
    // PDF links expire, so they are not restored after a reload.
    if (item.type === "document") return;
    history.push(item);
    saveHistory(history);
  }

  // ---- quick replies, picked from what the bot just asked ----
  const MENU = ["1 Criar CV", "2 Comparar com vaga", "3 Carta", "4 Entrevista"];
  const CHIP_SETS = [
    [/Responda com um número|Responda 1, 2, 3 ou 4/, MENU],
    [/não cabe numa página no modelo/, ["3 Compacto", "mais curto"]],
    [/Escolha o modelo do CV/, ["1 Clássico", "2 Moderno", "3 Compacto"]],
    [/Responda \*OK\*/, ["OK", "mais curto", "mais formal"]],
    [/Confirma\?/, ["SIM", "menu"]],
    [/\*mesma\*/, ["mesma"]],
    [/Escreva \*modelo\* para mudar/, ["modelo", "2 Comparar com vaga", "menu"]],
    [/Escreva \*2\* para o comparar/, ["2 Comparar com vaga", "menu"]],
    [/Escreva \*3\* para uma carta/, ["3 Carta", "4 Entrevista", "menu"]],
    [/Fim do treino/, ["4 Entrevista", "menu"]],
    [/escreva \*1\* para o criar/i, ["1 Criar CV", "menu"]],
    [/para recomeçar/, ["oi"]],
    [/Reveja e ajuste|Tente de novo/, ["menu"]],
  ];
  function showChips(lastText) {
    chips.innerHTML = "";
    const set = CHIP_SETS.find(([re]) => re.test(lastText || ""));
    for (const label of set ? set[1] : []) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip";
      b.textContent = label;
      // "1 Criar CV" sends "1"; other chips send their label.
      b.addEventListener("click", () => sendText(/^\d /.test(label) ? label[0] : label));
      chips.appendChild(b);
    }
  }

  // ---- sending ----
  async function sendText(text) {
    text = text.trim();
    if (!text || busy) return;
    busy = true;
    send.disabled = true;
    chips.innerHTML = "";
    const mine = { who: "me", body: text };
    render(mine);
    remember(mine);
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
      replies = data.replies ||
        [{ type: "text", body: res.status === 422 ? "Mensagem longa demais." : "Ocorreu um erro. Tente de novo." }];
    } catch {
      replies = [{ type: "text", body: "Sem ligação. Verifique a internet e tente de novo." }];
    }
    typing.remove();

    const deleted = replies.some((r) => r.type === "text" && /dados foram apagados/.test(r.body));
    if (deleted) { clearHistory(); history = []; log.innerHTML = ""; }
    for (const r of replies) { render(r); if (!deleted) remember(r); }
    const lastText = [...replies].reverse().find((r) => r.type === "text");
    showChips(lastText && lastText.body);

    busy = false;
    send.disabled = false;
    input.focus();
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value;
    input.value = "";
    autosize();
    sendText(text);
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
  document.getElementById("menu-btn").addEventListener("click", () => sendText("menu"));

  // ---- start ----
  if (history.length) {
    history.forEach(render);
    const last = [...history].reverse().find((h) => h.who !== "me");
    showChips(last && last.body);
  } else {
    render({ type: "text", body: "Olá! Sou o *CV Coach*. Ajudo a criar o seu CV, compará-lo com uma vaga e encontrar cursos para o que falta.\n\nToque em *Começar*." });
    chips.innerHTML = "";
    const b = document.createElement("button");
    b.type = "button"; b.className = "chip"; b.textContent = "Começar";
    b.addEventListener("click", () => sendText("oi"));
    chips.appendChild(b);
  }
})();
