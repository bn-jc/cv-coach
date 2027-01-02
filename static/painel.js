// Usage dashboard: reads /stats with the STATS_TOKEN and draws it.
// No libraries (the page's CSP only allows scripts from this site), so the
// charts are small hand-made SVGs. All text is set with textContent.
(() => {
  "use strict";

  const TOKEN_KEY = "lena_stats_token";   // sessionStorage: this tab only
  const MZN_PER_USD = 63.9;               // Banco de Moçambique, June 2026
  const DAYS = 30;
  const SVG = "http://www.w3.org/2000/svg";

  const $ = (id) => document.getElementById(id);
  const tooltip = $("tooltip");
  let lastData = null;

  // ---------- formatting ----------
  // Portuguese number style everywhere: 1 234,5. Month names written out, so
  // every browser shows "10 out" (some lack the locale data).
  const nf = new Intl.NumberFormat("pt-PT");
  const dec = (v, d) => new Intl.NumberFormat("pt-PT", { minimumFractionDigits: d, maximumFractionDigits: d }).format(v);
  const MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
  const usd = (v) => v == null ? "—" : "US$ " + dec(v, v < 1 ? 3 : 2);
  const mzn = (v) => v == null ? "—" : nf.format(Math.round(v * MZN_PER_USD)) + " MT";
  const int = (v) => nf.format(v || 0);
  const day = (iso) => `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;
  const plural = (n, one, many) => `${int(n)} ${n === 1 ? one : many}`;

  const KINDS = {
    draft_cv: "Criar CV", revise_cv: "Editar CV", extract_requirements: "Ler a vaga",
    judge_requirements: "Comparar requisitos", cover_letter: "Carta",
    interview_questions: "Perguntas de entrevista", interview_feedback: "Feedback de entrevista",
  };
  const CHANNELS = { web: "Website", whatsapp: "WhatsApp", test: "Teste (/chat)", unknown: "Sem canal" };
  const LAYOUTS = { classico: "Clássico", moderno: "Moderno", compacto: "Compacto" };
  const PROFILES = { student: "Estudantes / recém-formados", worker: "Já trabalham" };

  function el(tag, attrs = {}, text) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text != null) e.textContent = text;
    return e;
  }
  function svgEl(tag, attrs = {}, text) {
    const e = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text != null) e.textContent = text;
    return e;
  }

  // Last DAYS dates in Maputo time (UTC+2), oldest first.
  function lastDays() {
    const now = new Date(Date.now() + 2 * 3600 * 1000);
    const out = [];
    for (let i = DAYS - 1; i >= 0; i--) {
      const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - i));
      out.push(d.toISOString().slice(0, 10));
    }
    return out;
  }
  function byDate(rows, key, dates) {
    const m = new Map(rows.map((r) => [r.date, r[key] || 0]));
    return dates.map((d) => m.get(d) || 0);
  }

  // ---------- tooltip ----------
  function showTip(evt, title, rows) {
    tooltip.replaceChildren(el("b", {}, title));
    for (const r of rows) {
      const row = el("div", { class: "row" });
      const name = el("span");
      if (r.cls) name.append(el("i", { class: "swatch " + r.cls, "aria-hidden": "true" }));
      name.append(document.createTextNode(r.name));
      row.append(name, el("span", {}, r.value));
      tooltip.append(row);
    }
    tooltip.hidden = false;
    const pad = 12, w = tooltip.offsetWidth, h = tooltip.offsetHeight;
    let x = evt.clientX + pad, y = evt.clientY + pad;
    if (x + w > window.innerWidth - 8) x = evt.clientX - w - pad;
    if (y + h > window.innerHeight - 8) y = evt.clientY - h - pad;
    tooltip.style.left = Math.max(8, x) + "px";
    tooltip.style.top = Math.max(8, y) + "px";
  }
  const hideTip = () => { tooltip.hidden = true; };

  // ---------- scales ----------
  function niceMax(v) {
    if (v <= 0) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
    return 10 * p;
  }
  // 0, half and max; count axes skip a half that isn't a whole number.
  function ticks(max, whole) {
    return [0, max / 2, max].filter((t) => !whole || Number.isInteger(t));
  }
  // Fewest decimals that show every tick exactly (0,005 needs three).
  function decimalsFor(max) {
    const step = max / 2;
    for (let d = 0; d < 6; d++) if (Math.abs(Math.round(step * 10 ** d) - step * 10 ** d) < 1e-9) return d;
    return 6;
  }

  function frame(container, height) {
    const width = Math.max(280, container.clientWidth || 600);
    const m = { top: 10, right: 16, bottom: 24, left: 44 };
    const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, role: "img" });
    return { svg, width, height, m, iw: width - m.left - m.right, ih: height - m.top - m.bottom };
  }

  function yAxis(f, max, fmt, whole) {
    for (const t of ticks(max, whole)) {
      const y = f.m.top + f.ih - (t / max) * f.ih;
      f.svg.append(svgEl("line", { class: t === 0 ? "baseline" : "grid", x1: f.m.left, x2: f.m.left + f.iw, y1: y, y2: y }));
      f.svg.append(svgEl("text", { x: f.m.left - 6, y: y + 4, "text-anchor": "end" }, fmt(t)));
    }
  }
  function xLabels(f, dates, xOf) {
    const idx = [0, Math.floor((dates.length - 1) / 2), dates.length - 1];
    for (const i of idx) {
      const anchor = i === 0 ? "start" : i === dates.length - 1 ? "end" : "middle";
      f.svg.append(svgEl("text", { x: xOf(i), y: f.height - 6, "text-anchor": anchor }, day(dates[i])));
    }
  }

  // Rounded top corners (4px), flat at the baseline.
  function columnPath(x, y, w, base) {
    const r = Math.min(4, w / 2, base - y);
    if (base - y <= 0.5) return "";
    return `M${x},${base}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${base}Z`;
  }

  function tableView(headers, rows, label) {
    const details = el("details");
    details.append(el("summary", {}, "Ver tabela"));
    const wrap = el("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": "Tabela: " + label });
    wrap.append(table(headers, rows));
    details.append(wrap);
    return details;
  }
  function table(headers, rows) {
    const t = el("table");
    const tr = el("tr");
    headers.forEach((h) => tr.append(el("th", { scope: "col" }, h)));
    const thead = el("thead");
    thead.append(tr);
    t.append(thead);
    const tb = el("tbody");
    rows.forEach((r) => {
      const row = el("tr");
      r.forEach((c) => row.append(el("td", {}, c)));
      tb.append(row);
    });
    t.append(tb);
    return t;
  }

  // ---------- charts ----------
  // Multi-line chart with legend, end labels and a crosshair tooltip.
  function lineChart(container, dates, series, label) {
    container.replaceChildren();
    const f = frame(container, 220);
    f.m.right = 84;                                    // room for end labels
    f.iw = f.width - f.m.left - f.m.right;
    f.svg.setAttribute("aria-label", label);
    const max = niceMax(Math.max(1, ...series.flatMap((s) => s.values)));
    const xOf = (i) => f.m.left + (dates.length === 1 ? f.iw / 2 : (i / (dates.length - 1)) * f.iw);
    const yOf = (v) => f.m.top + f.ih - (v / max) * f.ih;
    yAxis(f, max, (t) => int(t), true);
    xLabels(f, dates, xOf);

    const cross = svgEl("line", { class: "crosshair", y1: f.m.top, y2: f.m.top + f.ih, visibility: "hidden" });
    f.svg.append(cross);
    const ends = [];
    series.forEach((s) => {
      const d = s.values.map((v, i) => `${i ? "L" : "M"}${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join("");
      f.svg.append(svgEl("path", { class: `line ${s.cls}`, d }));
      const last = s.values.length - 1;
      ends.push({ s, y: yOf(s.values[last]) });
    });
    // End labels, nudged apart so they don't overlap.
    ends.sort((a, b) => a.y - b.y);
    for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 14) ends[i].y = ends[i - 1].y + 14;
    // Equal values pile up at the bottom: push them back up, above the dates.
    const floor = f.m.top + f.ih;
    for (let i = ends.length - 1; i >= 0; i--) {
      const limit = i === ends.length - 1 ? floor : ends[i + 1].y - 14;
      if (ends[i].y > limit) ends[i].y = limit;
    }
    ends.forEach(({ s, y }) => {
      f.svg.append(svgEl("text", { class: "label-strong", x: f.m.left + f.iw + 8, y: y + 4 },
        `${s.name} ${int(s.values[s.values.length - 1])}`));
    });
    const dots = series.map((s) => {
      const c = svgEl("circle", { class: `dot ${s.cls}`, r: 4, visibility: "hidden" });
      f.svg.append(c);
      return c;
    });
    const hit = svgEl("rect", { class: "hit", x: f.m.left, y: f.m.top, width: f.iw, height: f.ih });
    hit.addEventListener("pointermove", (evt) => {
      const box = f.svg.getBoundingClientRect();
      const px = ((evt.clientX - box.left) / box.width) * f.width;
      const i = Math.max(0, Math.min(dates.length - 1, Math.round(((px - f.m.left) / f.iw) * (dates.length - 1))));
      cross.setAttribute("x1", xOf(i)); cross.setAttribute("x2", xOf(i)); cross.setAttribute("visibility", "visible");
      series.forEach((s, k) => {
        dots[k].setAttribute("cx", xOf(i)); dots[k].setAttribute("cy", yOf(s.values[i]));
        dots[k].setAttribute("visibility", "visible");
      });
      showTip(evt, day(dates[i]), series.map((s) => ({ name: s.name, value: int(s.values[i]), cls: s.cls })));
    });
    hit.addEventListener("pointerleave", () => {
      cross.setAttribute("visibility", "hidden");
      dots.forEach((d) => d.setAttribute("visibility", "hidden"));
      hideTip();
    });
    f.svg.append(hit);
    container.append(f.svg);

    const legend = el("ul", { class: "legend" });
    series.forEach((s) => {
      const li = el("li");
      li.append(el("i", { class: "swatch " + s.cls, "aria-hidden": "true" }), document.createTextNode(s.name));
      legend.append(li);
    });
    container.append(legend);
    container.append(tableView(["Dia", ...series.map((s) => s.name)],
      dates.map((d, i) => [day(d), ...series.map((s) => int(s.values[i]))]), label));
  }

  // Single-series columns, one per day, with a hover tooltip per column.
  function columnChart(container, dates, values, opts) {
    container.replaceChildren();
    const f = frame(container, 200);
    f.svg.setAttribute("aria-label", opts.label);
    const max = niceMax(Math.max(opts.minMax || 1, ...values));
    const slot = f.iw / dates.length;
    const gap = Math.min(2, slot * 0.3);
    const base = f.m.top + f.ih;
    yAxis(f, max, (t) => opts.axisFmt(t, max), opts.whole);
    xLabels(f, dates, (i) => f.m.left + slot * i + slot / 2);
    const bars = values.map((v, i) => {
      const y = base - (v / max) * f.ih;
      const p = svgEl("path", { class: "bar " + opts.cls, d: columnPath(f.m.left + slot * i + gap / 2, y, slot - gap, base) });
      f.svg.append(p);
      return p;
    });
    values.forEach((v, i) => {
      const hit = svgEl("rect", { class: "hit", x: f.m.left + slot * i, y: f.m.top, width: slot, height: f.ih });
      hit.addEventListener("pointermove", (evt) => {
        bars.forEach((b, k) => b.classList.toggle("dim", k !== i));
        showTip(evt, day(dates[i]), opts.tip(v, i));
      });
      hit.addEventListener("pointerleave", () => { bars.forEach((b) => b.classList.remove("dim")); hideTip(); });
      f.svg.append(hit);
    });
    container.append(f.svg);
    container.append(tableView(["Dia", opts.column], dates.map((d, i) => [day(d), opts.cellFmt(values[i])]), opts.label));
  }

  // Horizontal bars for a handful of named counts, labelled directly.
  function hbarChart(container, items, cls, emptyText, labelW = 90) {
    container.replaceChildren();
    if (!items.length) {
      container.append(el("p", { class: "empty" }, emptyText));
      return;
    }
    const rowH = 30, valueW = 64;
    const f = frame(container, items.length * rowH + 4);
    const max = Math.max(...items.map((d) => d.value));
    const w = f.width - labelW - valueW;
    const total = items.reduce((a, d) => a + d.value, 0);
    // Rounded shares that add up to 100 (largest remainder).
    const raw = items.map((d) => (d.value / total) * 100);
    const pct = raw.map(Math.floor);
    raw.map((r, i) => [r - pct[i], i]).sort((x, y) => y[0] - x[0])
      .slice(0, 100 - pct.reduce((a, v) => a + v, 0)).forEach(([, i]) => { pct[i] += 1; });
    items.forEach((d, i) => {
      const y = i * rowH + 4, bw = Math.max(2, (d.value / max) * w);
      f.svg.append(svgEl("text", { class: "label-strong", x: 0, y: y + 15 }, d.name));
      const r = Math.min(4, bw / 2);
      f.svg.append(svgEl("path", {
        class: "bar " + cls,
        d: `M${labelW},${y}H${labelW + bw - r}Q${labelW + bw},${y} ${labelW + bw},${y + r}V${y + 20 - r}Q${labelW + bw},${y + 20} ${labelW + bw - r},${y + 20}H${labelW}Z`,
      }));
      f.svg.append(svgEl("text", { class: "label-strong", x: labelW + bw + 6, y: y + 15 },
        `${int(d.value)} · ${pct[i]}%`));
    });
    f.svg.setAttribute("aria-label", container.closest("section").querySelector("h2").textContent);
    container.append(f.svg);
  }

  // ---------- page sections ----------
  function kpi(label, value, note) {
    const box = el("div", { class: "kpi" });
    box.append(el("span", { class: "label" }, label), el("span", { class: "value" }, value));
    if (note) box.append(el("span", { class: "note" }, note));
    return box;
  }

  function status(ok, text, detail) {
    const p = el("p", { class: "status " + (ok ? "good" : "critical") });
    p.append(el("span", { class: "icon", "aria-hidden": "true" }, ok ? "✓" : "!"),
             el("span", { class: "text" }, text));
    if (detail) p.append(el("span", { class: "detail" }, detail));
    return p;
  }

  function render(data) {
    lastData = data;
    const t = data.totals || {}, llm = data.llm || {};
    // "2026-11-06 18:51:58" (Maputo time) -> "6 nov 2026" / "6 nov às 18:51"
    $("since").textContent = data.first_event
      ? `Dados desde ${day(data.first_event)} ${data.first_event.slice(0, 4)} · ` +
        `último uso ${day(data.last_event)} às ${data.last_event.slice(11, 16)}`
      : "Ainda sem uso registado.";

    $("kpis").replaceChildren(
      kpi("Utilizadores", int(data.users_total), `${plural(data.users_active_7d, "ativo", "ativos")} nos últimos 7 dias`),
      kpi("Voltaram", int(data.returning_users), "usaram em 2 ou mais dias"),
      kpi("CVs feitos", int(t.cv_completed), `${plural(data.users_with_cv, "pessoa", "pessoas")} com CV`),
      kpi("Word enviados", int(t.docx_sent), "o formato padrão (editável)"),
      kpi("PDFs pedidos", int(t.pdf_sent),
          t.docx_sent ? `${Math.round(100 * (t.pdf_sent || 0) / t.docx_sent)}% de quem recebeu o Word` : ""),
      kpi("Comparações com vagas", int(t.gap_report)),
      kpi("Custo da IA", usd(llm.estimated_cost_usd), `≈ ${mzn(llm.estimated_cost_usd)} · ${int(llm.calls)} chamadas`),
      kpi("Custo por CV", usd(llm.cost_per_cv_usd), llm.cost_per_cv_usd != null ? `≈ ${mzn(llm.cost_per_cv_usd)}` : "ainda sem CVs"),
    );
    const pay = data.payments || {};
    if (pay.confirmed || pay.pending || pay.rejected) {
      const costMt = Math.round((llm.estimated_cost_usd || 0) * MZN_PER_USD);
      $("kpis").append(
        kpi("Receita", int(pay.revenue_mt) + " MT", `${plural(pay.confirmed, "pagamento", "pagamentos")} confirmados`),
        kpi("Receita − custo da IA", int(pay.revenue_mt - costMt) + " MT", `custo da IA ≈ ${int(costMt)} MT`),
      );
    }

    const dates = lastDays();
    const daily = data.daily || [];
    lineChart($("c-activity"), dates, [
      { name: "CVs", cls: "s1", values: byDate(daily, "cv_completed", dates) },
      { name: "Ficheiros", cls: "s2",                     // Word (default) + PDF downloads
        values: byDate(daily, "docx_sent", dates).map((v, i) => v + byDate(daily, "pdf_sent", dates)[i]) },
      { name: "Vagas", cls: "s3", values: byDate(daily, "gap_report", dates) },
    ], "CVs, PDFs e comparações com vagas por dia");

    const users = byDate(daily, "active_users", dates);
    columnChart($("c-users"), dates, users, {
      cls: "s1", label: "Pessoas ativas por dia", column: "Pessoas",
      axisFmt: (v) => int(v), cellFmt: int, whole: true,
      tip: (v) => [{ name: "Pessoas ativas", value: int(v), cls: "s1" }],
    });

    const cost = byDate(llm.daily || [], "cost_usd", dates);
    const calls = byDate(llm.daily || [], "calls", dates);
    columnChart($("c-cost"), dates, cost, {
      cls: "s1", label: "Custo da IA por dia em dólares", column: "US$", minMax: 0.01,
      axisFmt: (v, max) => dec(v, decimalsFor(max)),   // the subtitle says US$
      cellFmt: (v) => dec(v, 3),
      tip: (v, i) => {
        return [{ name: "Custo", value: usd(v), cls: "s1" }, { name: "Em meticais", value: mzn(v) },
                { name: "Chamadas", value: int(calls[i]) }];
      },
    });

    const layouts = Object.entries(data.layouts || {})
      .map(([k, v]) => ({ name: LAYOUTS[k] || k, value: v }))
      .sort((a, b) => b.value - a.value);
    hbarChart($("c-layouts"), layouts, "s1", "Ainda ninguém escolheu um modelo.");

    const profiles = Object.entries(data.profiles || {})
      .map(([k, v]) => ({ name: PROFILES[k] || k, value: v }))
      .sort((a, b) => b.value - a.value);
    hbarChart($("c-profiles"), profiles, "s1", "Ainda ninguém começou um CV.", 190);

    const errors = data.errors || {};
    const health = $("health");
    health.replaceChildren(
      status(!errors.llm, errors.llm ? plural(errors.llm, "erro da IA", "erros da IA") : "Sem erros da IA",
             llm.errors ? plural(llm.errors, "chamada falhada", "chamadas falhadas") + " no total" : ""),
      status(!errors.server, errors.server ? plural(errors.server, "erro do servidor", "erros do servidor")
                                           : "Sem erros do servidor"),
      el("p", { class: "sub" },
         `${plural(data.data_expired || 0, "utilizador apagado", "utilizadores apagados")} por inatividade · ` +
         `${plural(t.data_deleted || 0, "pediu", "pediram")} para apagar os dados`),
    );

    const kinds = Object.entries(llm.by_kind || {}).sort((a, b) => b[1].cost_usd - a[1].cost_usd);
    $("kinds").replaceChildren(kinds.length ? table(
      ["Tarefa", "Chamadas", "Erros", "Tokens entrada (média)", "Tokens saída (média)", "Tempo médio", "Custo"],
      kinds.map(([k, r]) => [KINDS[k] || k, int(r.calls), int(r.errors), int(r.avg_input_tokens),
                             int(r.avg_output_tokens), `${dec(r.avg_seconds, 1)} s`, usd(r.cost_usd)]),
    ) : el("p", { class: "empty" }, "Ainda sem chamadas à IA."));

    // Events with no channel are system ones (expiry), not students.
    const ch = Object.entries(data.by_channel || {}).filter(([, r]) => r.messages || r.users);
    $("channels").replaceChildren(ch.length ? table(
      ["Canal", "Pessoas", "Msgs", "CVs", "Word", "PDFs", "Vagas"],
      ch.map(([k, r]) => [CHANNELS[k] || k, int(r.users), int(r.messages), int(r.cv_completed),
                          int(r.docx_sent), int(r.pdf_sent), int(r.gap_report)]),
    ) : el("p", { class: "empty" }, "Ainda sem mensagens."));

    $("updated").textContent = "Atualizado às " + new Date().toLocaleTimeString("pt-PT", { hour: "2-digit", minute: "2-digit" });
  }

  // ---------- payments to confirm ----------
  function renderPayments(list, tok) {
    const card = $("pay-card"), box = $("pay-list");
    card.hidden = !list.enabled && !list.payments.length;
    if (card.hidden) return;
    box.replaceChildren();
    if (!list.payments.length) {
      box.append(el("p", { class: "empty" }, "Nenhum pagamento à espera."));
      return;
    }
    const t = el("table"), head = el("tr");
    ["Referência", "Código da transação", "Valor", "Recebido", "Decisão"].forEach((h) => head.append(el("th", { scope: "col" }, h)));
    const thead = el("thead"); thead.append(head); t.append(thead);
    const tb = el("tbody");
    const msg = el("p", { class: "msg", role: "status" });
    list.payments.forEach((p) => {
      const tr = el("tr");
      // Maputo time (UTC+2), like the rest of the page, whatever the browser's clock.
      const maputo = new Date(p.created * 1000 + 2 * 3600 * 1000).toISOString();
      tr.append(el("td", {}, p.ref), el("td", { class: "code" }, p.code), el("td", {}, int(p.amount) + " MT" + (p.plan === "smart" ? " · Smart" : "")),
                el("td", {}, `${day(maputo.slice(0, 10))} ${maputo.slice(11, 16)}`));
      const actions = el("td", { class: "actions" });
      const ok = el("button", { type: "button" }, "Confirmar");
      const no = el("button", { type: "button", class: "reject" }, "Rejeitar");
      // Two taps for each decision: the first asks, the second does it.
      const decide = (btn, action, label) => {
        let armed = false, timer;
        btn.addEventListener("click", async () => {
          if (!armed) {
            armed = true; btn.textContent = label; btn.classList.add("armed");   // filled only once asked
            timer = setTimeout(() => { armed = false; btn.classList.remove("armed"); btn.textContent = action === "confirm" ? "Confirmar" : "Rejeitar"; }, 4000);
            return;
          }
          clearTimeout(timer); ok.disabled = no.disabled = true;
          const r = await fetch(`/api/payments/${encodeURIComponent(p.ref)}`, {
            method: "POST", cache: "no-store",
            headers: { Authorization: "Bearer " + tok, "Content-Type": "application/json" },
            body: JSON.stringify({ action }),
          }).catch(() => null);
          if (r && r.ok) {
            msg.textContent = action === "confirm"
              ? `${p.ref} confirmado: o estudante recebe os ficheiros na próxima mensagem.`
              : `${p.ref} rejeitado: o estudante será avisado e pode enviar outro código.`;
            tr.remove();
            if (!tb.children.length) box.replaceChildren(el("p", { class: "empty" }, "Nenhum pagamento à espera."), msg);
          } else {
            msg.textContent = "Não foi possível guardar. Tente de novo.";
            ok.disabled = no.disabled = false; armed = false; btn.classList.remove("armed");
            btn.textContent = action === "confirm" ? "Confirmar" : "Rejeitar";
          }
        });
      };
      decide(ok, "confirm", "Sim, confirmar"); decide(no, "reject", "Sim, rejeitar");
      actions.append(ok, no);
      tr.append(actions);
      tb.append(tr);
    });
    t.append(tb);
    box.append(t, msg);
  }

  // ---------- loading ----------
  function token() {
    try { return sessionStorage.getItem(TOKEN_KEY) || ""; } catch { return ""; }
  }
  function saveToken(v) {
    try { v ? sessionStorage.setItem(TOKEN_KEY, v) : sessionStorage.removeItem(TOKEN_KEY); } catch { /* private mode */ }
  }

  let memoryToken = "";
  async function load() {
    const tok = memoryToken || token();
    if (!tok) return showLogin("");
    let r;
    try {
      r = await fetch("/stats", { headers: { Authorization: "Bearer " + tok }, cache: "no-store" });
    } catch {
      return showLogin("Sem ligação ao servidor. Tente de novo.");
    }
    if (r.status === 401) { memoryToken = ""; saveToken(""); return showLogin("Token errado."); }
    if (r.status === 404) return showLogin("O /stats está desligado: defina STATS_TOKEN no Coolify.");
    if (!r.ok) return showLogin(`Erro do servidor (${r.status}).`);
    const data = await r.json();
    const pr = await fetch("/api/payments?status=pending", { headers: { Authorization: "Bearer " + tok }, cache: "no-store" }).catch(() => null);
    $("login").hidden = true;
    $("dash").hidden = false;        // visible first, so the charts can measure their width
    $("actions").hidden = false;
    render(data);
    if (pr && pr.ok) renderPayments(await pr.json(), tok);
  }
  function showLogin(msg) {
    $("dash").hidden = true;
    $("actions").hidden = true;
    $("login").hidden = false;
    $("login-error").textContent = msg;
    $("token").focus();
  }

  $("login").addEventListener("submit", (e) => {
    e.preventDefault();
    memoryToken = $("token").value.trim();
    saveToken(memoryToken);
    $("token").value = "";
    load();
  });
  $("refresh").addEventListener("click", load);
  $("logout").addEventListener("click", () => { memoryToken = ""; saveToken(""); showLogin(""); });
  let resizeTimer;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (lastData && !$("dash").hidden) render(lastData); }, 150);
  });

  load();
})();
