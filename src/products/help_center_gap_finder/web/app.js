import { $, action, api as call, busy, el, say, showUser } from "/static/common.js";

const api = (path, ...rest) => call("/help-center-gap-finder" + path, ...rest);
const STATES = { open: "To do", planned: "Planned", written: "Written", ignored: "Not needed" };
const COVERAGE = { missing: "Missing", weak: "Thin", covered: "Covered" };
const STATUS = { working: "Working", ready: "Ready", failed: "Failed" };
const PAGE = 50, POLL_MS = 1500;
let list = [], current = null, topics = [], selected = null, topic = null, tickets = [], loose = [];
let timer = 0, following = 0;

const pause = () => new Promise((done) => setTimeout(done, POLL_MS));
const bullets = (items, className = "") => el("ul", { className }, ...items.map((i) => el("li", {}, i)));
const plural = (n, one) => `${n.toLocaleString()} ${one}${n === 1 ? "" : "s"}`;
function note(id, text) { $(id).hidden = !text; $(id).textContent = text ?? ""; }

// Analyses
async function loadList(older = false) {
  const page = await api(`/analyses?limit=${PAGE}` + (older ? `&before=${list.at(-1).id}` : ""));
  list = older ? [...list, ...page] : page;
  $("older").hidden = page.length < PAGE;
  renderList();
}
function renderList() {
  $("analyses").replaceChildren(...list.map((a) => {
    const b = action("", () => openAnalysis(a.id));
    b.append(el("span", { textContent: a.name }), el("small", { textContent: `${STATUS[a.status]}, ${new Date(a.created_at).toLocaleDateString()}` }));
    if (current?.id === a.id) b.setAttribute("aria-current", "true");
    return el("li", {}, b);
  }));
  if (!list.length) $("analyses").append(el("li", { className: "soft", textContent: "No analyses yet." }));
}
function showStart() {
  current = topic = null; clearTimeout(timer);
  $("start").hidden = false; $("results").hidden = $("detail").hidden = true;
  renderList();
}
async function openAnalysis(id) {
  say("Loading…");
  try { await show(await api(`/analyses/${id}`)); say(""); } catch (e) { say(e.message, true); }
}
async function show(analysis) {
  clearTimeout(timer);
  current = analysis; topics = []; tickets = []; loose = []; topic = selected = null;
  $("start").hidden = true; $("results").hidden = false; $("detail").hidden = true;
  $("found").replaceChildren(); note("search-notice", ""); $("loose").open = false;
  list = list.map((a) => (a.id === analysis.id ? analysis : a)); renderList();
  renderAnalysis();
  if (analysis.status === "working") return follow(analysis.id);
  if (analysis.status !== "ready") return;
  await moreTopics();
  if (topics.length) await pick(topics[0].id, false);
}
function follow(id) {
  timer = setTimeout(async () => {
    try {
      const fresh = await api(`/analyses/${id}`);
      if (current?.id !== id) return;
      if (fresh.status === "working") follow(id); else await show(fresh);
    } catch (e) { say(e.message, true); if (current?.id === id) follow(id); }
  }, POLL_MS);
}
function renderAnalysis() {
  const a = current, ready = a.status === "ready";
  $("title").textContent = a.name;
  $("summary").textContent = ready ? `${a.gap_tickets.toLocaleString()} of ${plural(a.ticket_count, "ticket")} are about ${plural(a.gap_topics, "topic")} your ${plural(a.article_count, "article")} do not seem to cover fully.`
    : a.status === "working" ? `Grouping ${plural(a.ticket_count, "ticket")} and comparing them with ${plural(a.article_count, "article")}. Large sets take a few minutes.` : "";
  note("notice", a.error ?? a.notice);
  $("ledger").hidden = !ready;
  $("loose").hidden = !a.unclustered_count;
  $("loose").querySelector("summary").textContent = `${plural(a.unclustered_count, "ticket")} did not fit a topic`;
}

// Topics
async function moreTopics() {
  const id = current.id, page = await api(`/analyses/${id}/topics?limit=${PAGE}` + (topics.length ? `&after=${topics.at(-1).id}` : ""));
  if (current?.id !== id) return;
  topics = [...topics, ...page];
  $("more-topics").hidden = page.length < PAGE;
  renderTopics();
}
function renderTopics() {
  $("rows").replaceChildren(...topics.map((t) => {
    const name = action(t.name, () => pick(t.id), "topic");
    name.setAttribute("aria-pressed", t.id === selected);
    return el("tr", { className: t.id === selected ? "on" : "" },
      el("td", {}, name, el("small", { textContent: t.terms.slice(0, 5).join(", ") })),
      el("td", { textContent: t.ticket_count }),
      el("td", {}, el("span", { className: `status ${t.status}`, textContent: COVERAGE[t.status] }), el("small", { textContent: t.article ? (byMeaning(t) ? `Similar meaning: “${t.article.title || t.article.id}”` : `${Math.round(t.coverage * 100)}% of its words in “${t.article.title || t.article.id}”`) : "No related article" })),
      el("td", {}, stateSelect(t)));
  }));
  if (!topics.length) $("rows").append(el("tr", {}, el("td", { colSpan: 4, textContent: "No two tickets share a topic. Try a larger export. Only English words are recognised." })));
}
function stateSelect(t) {
  const select = el("select", { ariaLabel: `Work on ${t.name}` }, ...Object.entries(STATES).map(([value, textContent]) => el("option", { value, textContent })));
  select.value = t.state;
  if (t.state_by) select.title = `Changed by ${t.state_by}`;
  select.onchange = () => busy(select, "Saving…", async () => {
    try { replace(await api(`/topics/${t.id}`, "PATCH", { expected: t.state, state: select.value })); }
    catch (e) { replace(await api(`/topics/${t.id}`)); throw e; }
    return "Saved.";
  });
  return select;
}
function replace(fresh) {
  topics = topics.map((t) => (t.id === fresh.id ? fresh : t));
  if (topic?.id === fresh.id) { topic = fresh; renderDetail(); }
  renderTopics();
}
async function pick(id, focus = true) {
  selected = id; renderTopics();
  try {
    const [found, page] = await Promise.all([api(`/topics/${id}`), api(`/topics/${id}/tickets?limit=${PAGE}`)]);
    if (selected !== id) return;
    topic = found; tickets = page; renderDetail();
    if (focus) $("detail").focus({ preventScroll: innerWidth > 1000 });
    if (topic.drafting) followOutline(id);
  } catch (e) { say(e.message, true); }
}
// An article below this share is listed only because its meaning is close.
const byMeaning = (t) => t.status === "weak" && t.coverage < 0.35;
function coverageText(t) {
  const title = t.article && (t.article.title || t.article.id);
  if (t.status === "covered") return `“${title}” uses most words of this topic, so it probably covers it. Read it to be sure. If it does, customers may not find it.`;
  if (byMeaning(t)) return `“${title}” is similar in meaning but uses other words. Check whether it answers these tickets. It does not mention: ${t.absent.join(", ") || "these terms in depth"}.`;
  return t.article ? `The closest article is “${title}”. It does not mention: ${t.absent.join(", ") || "these terms in depth"}.` : "No article uses the words of this topic.";
}
function renderDetail() {
  const t = topic, draft = action(t.drafting ? "Writing the outline…" : t.outline ? "Draft again with AI" : "Draft an outline with AI", requestOutline, "main");
  draft.disabled = t.drafting;
  const more = tickets.length < t.ticket_count && action("Show more tickets", moreTickets, "link");
  $("detail").hidden = false;
  $("detail").replaceChildren(el("h2", { textContent: t.name }), el("p", { textContent: coverageText(t) }), draft,
    ...(t.outline_error ? [el("p", { className: "note", textContent: `No new outline: ${t.outline_error}` })] : []),
    ...(t.outline ? [outlineView(t)] : []),
    el("h3", { textContent: `Tickets (${t.ticket_count})` }),
    ...tickets.map((k) => el("div", { className: "ticket" }, el("strong", { textContent: k.title }), " ", el("small", { textContent: k.id }), el("p", { textContent: k.body }))),
    more || "");
}
async function moreTickets(e) {
  const id = topic.id;
  await busy(e.target, "Loading…", async () => {
    const page = await api(`/topics/${id}/tickets?limit=${PAGE}&after=${tickets.at(-1).position}`);
    if (topic?.id === id) { tickets = [...tickets, ...page]; renderDetail(); }
  });
}
function outlineView(t) {
  const o = t.outline, failed = [...o.rejected, ...o.warnings];
  return el("div", { className: "outline" }, el("h3", { textContent: o.title }),
    el("small", { textContent: `AI outline, requested by ${t.outline_by}. Check it with the product team before you write.` }),
    el("h3", { textContent: "Questions customers asked" }), o.questions.length ? bullets(o.questions.map((q) => `${q.question} (${q.ticket_id}: “${q.quote}”)`)) : el("p", { textContent: "No question could be verified." }),
    ...o.sections.flatMap((s) => [el("h3", { textContent: s.heading }), bullets(s.points)]),
    el("h3", { textContent: "Confirm with the product team" }), bullets(o.facts_to_confirm),
    ...(failed.length ? [el("h3", { textContent: "Failed checks" }), bullets(failed, "fail")] : []),
    el("div", { className: "row" }, action("Copy as Markdown", async () => {
      try { await navigator.clipboard.writeText(o.markdown); say("Copied."); } catch { say("Could not copy. Select the text instead.", true); }
    })));
}
const requestOutline = (e) => busy(e.target, "Starting…", async () => {
  const fresh = await api(`/topics/${topic.id}/outline`, "POST");
  replace(fresh); followOutline(fresh.id);
});
async function followOutline(id) {
  const mine = ++following; // Opening a topic again replaces the earlier loop.
  while (mine === following && topic?.id === id && topic.drafting) {
    await pause();
    if (mine !== following || topic?.id !== id) return;
    try { const fresh = await api(`/topics/${id}`); if (!fresh.drafting) replace(fresh); } catch (e) { say(e.message, true); }
  }
}

// Search and leftover tickets
$("search").onsubmit = (event) => {
  event.preventDefault();
  const id = current.id, query = new FormData(event.target).get("query");
  busy(event.submitter, "Searching…", async () => {
    let found = await api(`/analyses/${id}/searches`, "POST", { query });
    while (found.status === "working") { await pause(); if (current?.id !== id) return; found = await api(`/searches/${found.id}`); }
    if (current?.id !== id) return;
    note("search-notice", found.notice);
    $("found").replaceChildren(...found.results.map((r) => el("li", { textContent: `${r.title || r.article_id} (${plural(r.matched_terms, "matching word")}${r.similarity === null ? "" : `, similarity ${r.similarity.toFixed(2)}`})` })));
    if (!found.results.length && found.status === "ready") note("search-notice", "No article matches.");
  });
};
async function moreLoose() {
  const id = current.id, page = await api(`/analyses/${id}/unclustered?limit=${PAGE}&after=${loose.at(-1)?.position ?? 0}`);
  if (current?.id !== id) return;
  loose = [...loose, ...page];
  $("more-loose").hidden = loose.length >= current.unclustered_count;
  $("loose").querySelector("ul").replaceChildren(...loose.map((t) => el("li", { textContent: `${t.id}: ${t.title || t.body.slice(0, 80)}` })));
}
$("loose").ontoggle = () => { if ($("loose").open && !loose.length) moreLoose().catch((e) => say(e.message, true)); };
$("more-loose").onclick = (e) => busy(e.target, "Loading…", moreLoose);
$("more-topics").onclick = (e) => busy(e.target, "Loading…", moreTopics);

$("new").onclick = () => { say(""); showStart(); };
$("older").onclick = (e) => busy(e.target, "Loading…", () => loadList(true));
async function added(analysis) { list = [analysis, ...list]; await show(analysis); }
$("upload").onsubmit = (event) => {
  event.preventDefault();
  const form = event.target, data = new FormData(form);
  if (!data.get("name").trim()) data.set("name", data.get("tickets").name.slice(0, 100));
  busy(event.submitter, "Uploading…", async () => { await added(await api("/analyses/csv", "POST", data)); form.reset(); });
};
$("sample").onclick = (e) => busy(e.target, "Adding…", async () => added(await api("/analyses/sample", "POST")));
$("delete").onclick = (e) => {
  if (!confirm(`Delete “${current.name}” and its outlines?`)) return;
  busy(e.target, "Deleting…", async () => { await api(`/analyses/${current.id}`, "DELETE"); await start(); });
};

async function start() {
  current = null;
  await loadList();
  if (list.length) await show(await api(`/analyses/${list[0].id}`)); else showStart();
}
say("Loading…");
showUser().then(start).then(() => say(""), (e) => say(e.message, true));
