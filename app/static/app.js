const $ = (id) => document.getElementById(id);
const state = {
  status: null,
  jobs: [],
  filter: "",
  token: sessionStorage.getItem("jw-token") || "",
  user: null,
  refreshing: false,
  refreshPending: false,
  page: 1,
  total: 0,
  feedView: 0,
};
// Numbered pages for the offer list, so a burst of new offers never pushes older ones out of reach.
const JOBS_PER_PAGE = 50;
const themePreferenceKey = "jw-theme";
// "New" means found since the previous visit; the cutoff moves when the tab is left.
const lastVisitKey = "jw-last-visit";
let newCutoff = Number(localStorage.getItem(lastVisitKey)) || Date.now() / 1000 - 3600;
const isNewJob = (job) => !job.applied && job.first_seen > newCutoff;
document.addEventListener("visibilitychange", () => {
  if (!state.token) return;
  if (document.hidden) localStorage.setItem(lastVisitKey, String(Date.now() / 1000));
  else newCutoff = Number(localStorage.getItem(lastVisitKey)) || newCutoff;
});
window.addEventListener("pagehide", () => {
  if (state.token) localStorage.setItem(lastVisitKey, String(Date.now() / 1000));
});
// Password managers sometimes put the saved login ("admin") into the offer
// searches, which silently hides new offers. A search box only keeps text the
// person typed, pasted or dropped there; anything else is wiped.
const typedSearch = new Map();
function guardSearchInput(id) {
  const input = $(id);
  let lastEdit = 0;
  const mark = () => (lastEdit = Date.now());
  for (const type of ["keydown", "beforeinput", "paste", "drop", "cut"])
    input.addEventListener(type, mark);
  // Registered before the page's own listeners, so it can stop them.
  input.addEventListener("input", (event) => {
    if (input.value && Date.now() - lastEdit > 1500) {
      input.value = typedSearch.get(id) || "";
      event.stopImmediatePropagation();
      return;
    }
    typedSearch.set(id, input.value);
  });
}
for (const id of ["job-query", "tracking-query", "employer-query"]) guardSearchInput(id);
// The search text to filter by; drops a value that was filled in silently.
function searchText(id) {
  const input = $(id);
  if (input.value && input.value !== typedSearch.get(id)) input.value = "";
  return input.value.trim();
}
function setTheme(theme) {
  const light = theme === "light";
  document.documentElement.dataset.theme = light ? "light" : "dark";
  document.querySelector('meta[name="theme-color"]').content = light
    ? "#f6f7fb"
    : "#08090d";
  const label = light ? "Dark mode" : "Light mode";
  $("theme-toggle").querySelector("span").textContent = label;
  $("theme-toggle").setAttribute("aria-pressed", String(light));
  const quick = document.querySelector(".icon-button[data-theme-toggle]");
  for (const [attribute, copy] of [["aria-label", "i18nAriaLabel"], ["title", "i18nTitle"]]) {
    delete quick.dataset[copy];
    quick.setAttribute(attribute, label);
  }
  document.dispatchEvent(new Event("jw-look"));
}
setTheme(localStorage.getItem(themePreferenceKey) === "light" ? "light" : "dark");
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const employerCatalog = JSON.parse($("employer-catalog").textContent);
const employerSources = Object.keys(employerCatalog);
const sourceNames = {
  linkedin: "LinkedIn",
  hellowork: "HelloWork",
  apec: "APEC",
  glassdoor: "Glassdoor",
  indeed: "Indeed",
  jobteaser: "JobTeaser",
  monster: "Monster",
  wttj: "Welcome to the Jungle",
  francetravail: "France Travail (Pôle emploi)",
  polytech: "Career Polytech",
  quirecrute: "QuiRecrute",
  stationf: "Station F",
  ...Object.fromEntries(employerSources.map((key) => [key, employerCatalog[key].name])),
};
const sources = Object.keys(sourceNames);
$("employer-options").innerHTML = employerSources.map((key) =>
  `<label class="checkbox-row" data-employer="${key}"><input type="checkbox" id="search-${key}" />${esc(sourceNames[key])}</label>`
).join("");
const employerGroup = document.createElement("optgroup");
employerGroup.label = "Company career sites";
for (const key of employerSources) {
  const option = document.createElement("option");
  option.value = key;
  option.textContent = sourceNames[key];
  employerGroup.append(option);
}
$("source-filter").append(employerGroup);
// "Select all" acts on the companies currently shown (all of them unless the search box filters the list).
const shownEmployers = () => employerSources.filter((key) => !$(`search-${key}`).closest("label").hidden);
function syncEmployerSelectAll() {
  const shown = shownEmployers();
  const checked = shown.filter((key) => $(`search-${key}`).checked).length;
  const box = $("employer-select-all");
  box.checked = shown.length > 0 && checked === shown.length;
  box.indeterminate = checked > 0 && checked < shown.length;
  box.disabled = shown.length === 0;
}
function updateEmployerCount() {
  const count = employerSources.filter((key) => $(`search-${key}`).checked).length;
  $("employer-selected-count").textContent = `${count} selected`;
  syncEmployerSelectAll();
}
$("employer-query").addEventListener("input", () => {
  const query = searchText("employer-query").toLocaleLowerCase();
  for (const key of employerSources)
    $(`search-${key}`).closest("label").hidden = !sourceNames[key].toLocaleLowerCase().includes(query);
  syncEmployerSelectAll();
});
$("employer-select-all").addEventListener("change", () => {
  const on = $("employer-select-all").checked;
  for (const key of shownEmployers()) $(`search-${key}`).checked = on;
  updateEmployerCount();
  updateContractNote();
  schedulePreview();
});
const safeJobUrl = (value) => {
  try {
    const url = new URL(value);
    const hosts = ["www.linkedin.com", "www.hellowork.com", "www.welcometothejungle.com",
      "candidat.francetravail.fr", "www.jobteaser.com", "career.polytech.network", "quirecrute.fr",
      "jobs.stationf.co",
      ...employerSources.map((key) => employerCatalog[key].host)];
    return url.protocol === "https:" && !url.username && !url.password &&
      (!url.port || url.port === "443") && hosts.includes(url.hostname) ? url.href : "#";
  } catch { return "#"; }
};
const sourceName = (source) => sourceNames[source] || source;
// Real website logo, with the two-letter badge kept underneath as the fallback.
const logo = (source) =>
  `<span class="source-logo has-img ${esc(source)}" data-source="${esc(source)}"><img class="source-logo-img" src="/logos/${encodeURIComponent(source)}.png" alt="" loading="lazy" decoding="async" /><span class="source-logo-text">${esc(sourceName(source).slice(0, 2))}</span></span>`;
document.addEventListener("error", (event) => {
  const img = event.target;
  if (img instanceof HTMLImageElement && img.parentElement?.classList.contains("source-logo")) {
    img.parentElement.classList.remove("has-img");
    img.remove();
  }
}, true);
const date = (timestamp) =>
  timestamp
    ? new Date(timestamp * 1000).toLocaleString([], {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "Not checked yet";
function age(timestamp) {
  const seconds = Math.max(0, Math.round(Date.now() / 1000 - timestamp));
  return seconds < 60
    ? `${seconds}s ago`
    : seconds < 3600
      ? `${Math.floor(seconds / 60)}m ago`
      : seconds < 86400
        ? `${Math.floor(seconds / 3600)}h ago`
        : date(timestamp);
}
function duration(milliseconds) {
  const seconds = milliseconds / 1000;
  return seconds < 60
    ? `${seconds.toFixed(1)}s`
    : seconds < 3600
      ? `${(seconds / 60).toFixed(1)}m`
      : `${(seconds / 3600).toFixed(1)}h`;
}
let toastTimer;
function toast(message, error = false) {
  $("toast").textContent = message;
  $("toast").className = `visible${error ? " error" : ""}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("toast").className = ""), 5000);
}
// The welcome page and the app are two views of one document; the class picks one.
function showSignedIn(signedIn) {
  document.documentElement.classList.toggle("signed-out", !signedIn);
  if (signedIn) return;
  for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
  // Nothing of this account stays behind for the next person to sign in.
  state.status = null;
  state.jobs = [];
  state.page = 1;
  $("jobs").replaceChildren();
}
function openAuth(view = "auth-form") {
  authView(view);
  if (!$("auth-dialog").open) $("auth-dialog").showModal();
}
// Someone who has used Job Watcher in this browser gets the sign-in box straight away.
const knownVisitor = () =>
  Object.keys(localStorage).some((key) => key === lastVisitKey || key.startsWith("jw-guide-"));
// Every change goes through here, so the button that asked for it can show its progress.
function api(path, options = {}) {
  const answer = request(path, options);
  return options.method && options.method !== "GET" ? Motion.work(answer) : answer;
}
async function request(path, { onResponse, ...options } = {}) {
  const response = await fetch(`/api/${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}),
      ...options.headers,
    },
  });
  if (response.status === 401 && path !== "auth/login") {
    if (typeof clearTrackingWorkspace === "function") clearTrackingWorkspace();
    state.token = "";
    sessionStorage.removeItem("jw-token");
    showSignedIn(false);
    openAuth();
    throw new Error("Sign in to continue.");
  }
  const data = await response.json();
  if (response.ok && onResponse) onResponse(response);
  if (!response.ok) {
    const detail = data.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail
              .map((issue) => {
                const reason = String(issue.msg || "Invalid value").replace(
                  /^Value error,\s*/,
                  "",
                );
                const field = Array.isArray(issue.loc)
                  ? issue.loc.filter((part) => part !== "body").join(" → ")
                  : "";
                return field ? `${field}: ${reason}` : reason;
              })
              .join("; ")
          : "The request was rejected. Check the form values and try again.";
    throw new Error(message);
  }
  return data;
}
function page(name) {
  document
    .querySelectorAll(".page")
    .forEach((el) => el.classList.toggle("active", el.id === `page-${name}`));
  document
    .querySelectorAll("[data-page]")
    .forEach((el) => {
      el.classList.toggle("active", el.dataset.page === name);
      if (el.dataset.page === name) el.setAttribute("aria-current", "page");
      else el.removeAttribute("aria-current");
    });
  // On phones the page may sit inside "More": light that button up instead.
  $("nav-more-toggle").classList.toggle("has-current", Boolean($("nav-more").querySelector(".active")));
  scrollTo(0, 0);
}
const isUnavailable = (source) =>
  (state.status?.unavailable_sources || []).includes(source);
// Career sites switched off because they never answer; unlike placeholders, still shown.
const pausedReason = (source) => state.status?.paused_sources?.[source];
// One status per source, shared by the health strip and the connection cards.
function sourceHealth(source, active) {
  const searches = active
      .filter((x) => x.sources.includes(source))
      .map((x) => ({ ...x, ...x.source_statuses.find((t) => t.source === source) })),
    errors = searches.filter((x) => x.error),
    latest = Math.max(0, ...searches.map((x) => x.last_success || 0)),
    pacing = state.status.sources.find((x) => x.source === source),
    cooling = searches.length && pacing?.pacing_status === "cooling_down",
    unavailable = isUnavailable(source),
    issue = state.status.source_issues?.[source];
  const [label, tone, problem] = !searches.length
    ? ["No searches", "idle", false]
    : unavailable
      ? [pausedReason(source) ? "Paused" : "Not available", "idle", false]
      : cooling
        ? ["Cooling down", "warning", true]
        : errors.length || issue?.kind === "failing"
          ? ["Needs attention", "warning", true]
          : issue?.kind === "stalled"
            ? ["Stalled", "warning", true]
            : !latest
              ? ["Starting", "idle", false]
              : ["Monitoring", "", false];
  return { searches, errors, latest, unavailable, label, tone, problem };
}
function renderHealthStrip(active) {
  // Only sources that work and that an active search uses count as tracked.
  const watched = sources
    .map((source) => ({ source, ...sourceHealth(source, active) }))
    .filter((h) => h.searches.length && !h.unavailable);
  const ok = watched.filter((h) => h.label === "Monitoring"),
    problems = watched.filter((h) => h.problem),
    starting = watched.filter((h) => h.label === "Starting"),
    latest = Math.max(0, ...watched.map((h) => h.latest));
  const tone = !state.status.monitor_running || problems.length ? "warning" : "";
  const shown = problems.slice(0, 3), more = problems.length - shown.length;
  const summary = !watched.length
    ? "No source is being watched yet"
    : `${ok.length} ${ok.length === 1 ? "source" : "sources"} watching${latest ? ` · last success ${esc(age(latest))}` : ""}`;
  const chip = (h) =>
    `<button type="button" class="health-chip ${h.tone}" data-health-source="${esc(h.source)}" title="${esc(h.errors[0]?.error || h.label)}"><b>${esc(sourceName(h.source))}</b> <span>${h.label}</span></button>`;
  $("kpi-healthy").textContent = watched.length ? `${ok.length}/${watched.length}` : "—";
  $("kpi-healthy").parentElement.classList.toggle("warning", ok.length < watched.length);
  $("health-strip").className = `health-strip ${tone}`;
  $("health-strip").innerHTML = `<span class="health-summary"><span class="dot${tone ? " error" : ""}"></span>${state.status.monitor_running ? summary : "Monitoring stopped"}</span>${shown.map(chip).join("")}${more ? `<button type="button" class="health-chip warning" data-health-source=""><span>+${more} more</span></button>` : ""}${starting.length ? `<span class="health-chip idle"><span>${starting.length} starting</span></span>` : ""}`;
}
function renderStatus() {
  const s = state.status,
    summary = s.summary,
    active = s.searches.filter((x) => x.enabled);
  state.user = s.user;
  $("current-user").textContent = s.user?.username || "";
  $("users-nav").classList.toggle("hidden", s.user?.role !== "admin");
  $("monitoring-nav").classList.toggle("hidden", s.user?.role !== "admin");
  $("activity-nav").classList.toggle("hidden", s.user?.role !== "admin");
  $("admin-label").classList.toggle("hidden", s.user?.role !== "admin");
  $("stat-jobs").textContent = summary.jobs;
  $("kpi-found").textContent = summary.found_24h ?? 0;
  $("kpi-last").textContent = summary.last_found_at ? age(summary.last_found_at) : "—";
  $("kpi-latency").textContent =
    summary.median_detection_to_delivery_ms == null
      ? "—"
      : duration(summary.median_detection_to_delivery_ms);
  $("stat-sent").textContent = summary.sent;
  $("stat-queue").textContent =
    `${summary.pending} waiting · ${summary.failed} failed`;
  $("stat-searches").textContent = active.length;
  $("search-count").textContent = s.searches.length;
  $("stat-latency").textContent =
    summary.median_detection_to_delivery_ms == null
      ? "—"
      : duration(summary.median_detection_to_delivery_ms);
  const p95 = summary.p95_detection_to_delivery_ms;
  $("stat-latency-detail").textContent =
    p95 == null
      ? "Typical time after discovery"
      : `All-time P95 ${duration(p95)} · ${summary.delayed_delivery_count} over 5m`;
  $("worker-label").textContent = s.monitor_running
    ? "Radar online"
    : "Monitoring stopped";
  $("worker-dot").classList.toggle("error", !s.monitor_running);
  $("updated").textContent =
    `Updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
  const renderConnection = (source) => {
    const h = sourceHealth(source, active);
    return `<article class="connection${h.unavailable ? " unavailable" : ""}">${logo(source)}<div><h3>${sourceName(source)}</h3><p>${h.searches.length} active ${h.searches.length === 1 ? "search" : "searches"} · ${h.unavailable ? esc(pausedReason(source) || "No working integration yet") : h.latest ? `Last success ${esc(age(h.latest))}` : "Awaiting first scan"}</p>${h.searches.length && !h.unavailable ? pacingDescription(source) : ""}</div><span class="badge ${h.tone}">${h.label}</span></article>`;
  };
  renderHealthStrip(active);
  // Hide placeholder sources and those no active search uses.
  const tracked = (key) => (!isUnavailable(key) || pausedReason(key)) && active.some((search) => search.sources.includes(key));
  const connectionList = (keys, empty) => {
    const shown = keys.filter(tracked);
    return shown.length
      ? shown.map(renderConnection).join("")
      : `<p class="muted connections-empty">${empty}</p>`;
  };
  $("connections").innerHTML = connectionList(
    sources.filter((key) => !employerCatalog[key]),
    "No active search uses a job board yet.",
  );
  $("employer-connections").innerHTML = connectionList(
    employerSources,
    "No active search uses a company career site yet.",
  );
  $("employer-active-count").textContent = `${employerSources.filter((key) => active.some((search) => search.sources.includes(key))).length} active`;
  // Guided first run: stays until there is a search and a Telegram bot.
  const hasSearch = s.searches.length > 0;
  $("telegram-banner").classList.toggle("hidden", hasSearch && s.telegram_configured);
  $("setup-step-search").classList.toggle("done", hasSearch);
  $("setup-step-telegram").classList.toggle("done", s.telegram_configured);
  $("setup-step-search").classList.toggle("current", !hasSearch);
  $("setup-step-telegram").classList.toggle("current", hasSearch && !s.telegram_configured);
  $("delivery-title").textContent = s.telegram_configured
    ? "Credentials configured"
    : "Not connected yet";
  $("delivery-description").textContent = s.telegram_configured
    ? `${summary.sent} delivered · ${summary.pending} waiting · ${summary.failed} failed. Send a test to verify the connection.`
    : "Add your own bot token and chat ID below. New alerts will wait in your private queue until connected.";
  $("telegram-error").textContent = s.telegram_error || "";
  $("test-telegram").disabled = !s.telegram_configured;
  $("retry-telegram").disabled = !summary.failed;
  renderSearches();
}
function empty(title, description, action = true) {
  return `<div class="empty"><div class="empty-mark">◎</div><h3>${title}</h3><p>${description}</p>${action ? '<button class="primary" data-action="new-search">＋ Create your first search</button>' : ""}</div>`;
}
function pageNumbers(current, last) {
  // LinkedIn style: first, last, and a window around the current page, gaps as "…".
  const wanted = new Set([1, last]);
  for (let n = current - 2; n <= current + 2; n++) if (n >= 1 && n <= last) wanted.add(n);
  const sorted = [...wanted].sort((a, b) => a - b), out = [];
  for (const n of sorted) {
    if (out.length && n - out[out.length - 1] === 2) out.push(n - 1);
    else if (out.length && n - out[out.length - 1] > 2) out.push("…");
    out.push(n);
  }
  return out;
}
function renderPager() {
  const pager = $("jobs-pager");
  const last = Math.max(1, Math.ceil(state.total / JOBS_PER_PAGE));
  if (state.total <= JOBS_PER_PAGE) {
    pager.innerHTML = "";
    pager.hidden = true;
    return;
  }
  pager.hidden = false;
  const current = state.page;
  const from = (current - 1) * JOBS_PER_PAGE + 1;
  const to = Math.min(current * JOBS_PER_PAGE, state.total);
  const buttons = pageNumbers(current, last)
    .map((n) =>
      n === "…"
        ? '<span class="pager-gap" aria-hidden="true">…</span>'
        : `<button class="pager-number${n === current ? " active" : ""}" data-jobs-page="${n}" aria-label="Page ${n}"${n === current ? ' aria-current="page"' : ""}>${n}</button>`,
    )
    .join("");
  pager.innerHTML = `<button class="pager-step" data-jobs-page="${current - 1}"${current === 1 ? " disabled" : ""} aria-label="Previous page">‹ Previous</button><span class="pager-numbers">${buttons}</span><button class="pager-step" data-jobs-page="${current + 1}"${current === last ? " disabled" : ""} aria-label="Next page">Next ›</button><span class="pager-range muted">${from}–${to} of ${state.total}</span>`;
}
// A new view of the feed: cover the old offers if the answer is not instant.
function coverFeed() {
  state.feedView++;
  Motion.showSkeleton(150);
}
function changeFeed() {
  coverFeed();
  return resetJobsPage();
}
function goToJobsPage(n) {
  const last = Math.max(1, Math.ceil(state.total / JOBS_PER_PAGE));
  const target = Math.min(Math.max(1, n), last);
  if (target === state.page) return;
  state.page = target;
  document.querySelector(".feed-header")?.scrollIntoView({ behavior: calmScroll(), block: "start" });
  coverFeed();
  void refresh();
}
function resetJobsPage() {
  state.page = 1;
  return refresh();
}
function renderJobs() {
  // Offers on several boards share one card; count cards, not board copies.
  $("feed-count").textContent =
    state.total - (state.jobs.length - groupAcrossBoards(state.jobs).length);
  renderPager();
  if (!state.jobs.length) {
    $("jobs").innerHTML = state.status?.searches.length
      ? empty(
          "No opportunities in this view yet",
          "Your radar will show jobs after the first successful scan. Try another filter, or check your saved searches for source errors.",
          false,
        )
      : empty(
          "Your next move is out there.",
          "Start with a keyword like cloud or DevOps, or choose IT for a broader search. Your radar takes it from there.",
        );
    return;
  }
  const badges = {
    baseline: ["Previously skipped", "idle"],
    pending: ["Waiting to send", "warning"],
    sent: ["Alert delivered", ""],
    failed: ["Delivery failed", "warning"],
    near_miss: ["Near miss · not alerted", "idle"],
    duplicate: ["Already alerted from another board", "idle"],
    muted: ["Telegram off for this search", "idle"],
  };
  const now = Date.now() / 1000;
  const newCount = state.jobs.filter((job) => isNewJob(job)).length;
  $("feed-new-count").textContent = `${newCount} new`;
  $("feed-new-count").classList.toggle("hidden", !newCount);
  const html = groupAcrossBoards(state.jobs)
    .map(({ job, others }) => {
      const badge = badges[job.status] || ["Unknown", "idle"];
      const possible =
        job.match_tier === "possible"
          ? '<span class="tag possible" title="Every subject term matches, but the job type differs">Possible match</span>'
          : "";
      const feedback =
        job.status === "near_miss" || job.match_tier === "possible"
          ? `<button class="text-button" data-relevant="${esc(job.key)}">Relevant? Improve my search</button><div class="term-suggestions" data-suggestions-for="${esc(job.key)}"></div>`
          : "";
      const safeUrl = safeJobUrl(job.url);
      const fresh = job.publication_precise && job.publication_sort_at &&
        now - job.publication_sort_at < 3600;
      const freshTag = fresh ? '<span class="tag fresh" title="Published less than an hour ago">&lt;1h</span>' : "";
      const newTag = isNewJob(job) ? '<span class="tag new" title="Found since your last visit">New</span>' : "";
      const matched = (job.matched_searches || []).length
        ? `<span class="job-search" translate="no" title="Matched by your saved search">⌕ ${esc(job.matched_searches.join(", "))}</span>`
        : "";
      return `<article class="job${job.applied ? " applied" : ""}${newTag ? " is-new" : ""}">${logo(job.source)}<div class="job-main"><h3><a translate="no" data-job-open="${esc(job.key)}" href="${esc(safeUrl)}" target="_blank" rel="noopener noreferrer">${esc(job.title)}</a>${job.priority ? '<span class="tag priority" title="Priority company">★ Priority</span>' : ""}${newTag}${freshTag}${possible}${job.feedback === "not_relevant" ? '<span class="tag dismissed" title="You marked this offer not relevant from Telegram">Not relevant</span>' : ""}</h3><div class="job-meta"><span class="job-company" translate="no">${esc(job.company)}</span><button class="star-company${job.priority ? " active" : ""}" data-priority-company="${esc(job.company)}" data-priority-on="${job.priority ? "1" : ""}" aria-label="${job.priority ? "Remove priority company" : "Make priority company"}" title="${job.priority ? "Remove priority company" : "Make priority company"}">${job.priority ? "★" : "☆"}</button><span>⌖ ${esc(job.location)}</span>${job.contract ? `<span class="job-contract">${esc(job.contract)}</span>` : ""}<span>${esc(sourceName(job.source))}</span>${job.published_label ? `<span>Published ${esc(job.published_label)}</span>` : ""}${matched}</div>${others.length ? `<p class="also-on">Also on ${others.map((other) => `<a data-job-open="${esc(other.key)}" href="${esc(safeJobUrl(other.url))}" target="_blank" rel="noopener noreferrer">${esc(sourceName(other.source))}</a>`).join(", ")}</p>` : ""}${job.error ? `<p class="search-error">${esc(job.error)}</p>` : ""}${feedback}${job.applied ? `<button class="text-button" data-track-offer="${esc(job.key)}">${job.tracked ? "View progress" : "Track application"}</button>` : ""}</div><div class="job-right">${job.applied ? '<div class="application-status"><span>✓ Applied</span><span aria-hidden="true">·</span><button aria-label="Undo applied" data-job-undo="' + esc(job.key) + '">Undo</button></div>' : `<span class="badge ${badge[1]}">${badge[0]}</span>`}<small>Found ${esc(age(job.first_seen))}</small><a data-job-open="${esc(job.key)}" href="${esc(safeUrl)}" target="_blank" rel="noopener noreferrer">View & apply ↗</a></div></article>`;
    })
    .join("");
  // Unchanged offers stay in place, so a hover or a focused link survives the refresh.
  if (html === renderedJobs && $("jobs").querySelector(".job")) return;
  renderedJobs = html;
  $("jobs").innerHTML = html;
}
let renderedJobs = "";
// F3: one card per offer across boards. The earliest-found copy leads (that is the
// one that was alerted); copies on other boards are listed as "Also on" links.
// Two postings on the same board stay separate: they can be two real openings.
function groupAcrossBoards(jobs) {
  const groups = [], byPrint = new Map();
  for (const job of jobs) {
    const group = job.fingerprint && byPrint.get(job.fingerprint);
    if (group && !group.some((item) => item.source === job.source)) group.push(job);
    else {
      const fresh = [job];
      groups.push(fresh);
      if (job.fingerprint && !group) byPrint.set(job.fingerprint, fresh);
    }
  }
  return groups.map((group) => {
    const lead = group.reduce((a, b) => (b.first_seen < a.first_seen ? b : a));
    return { job: lead, others: group.filter((item) => item !== lead) };
  });
}
function pacingDescription(source) {
  const pacing = state.status.sources.find((x) => x.source === source);
  if (pacing?.pacing_status === "cooling_down") {
    return `<p class="search-error">${sourceName(source)} cooling down until ${esc(date(pacing.cooldown_until))}. Requests resume at least ${Math.ceil(pacing.gap_seconds)}s apart.</p>`;
  }
  if (pacing?.pacing_status === "recovering") {
    return `<p>Recovering after rate limiting · requests at least ${Math.ceil(pacing.gap_seconds)}s apart.</p>`;
  }
  return "";
}
function renderSearches() {
  // Rebuilding the cards now would cut off a press or a sliding switch.
  if (Motion.busy()) return Motion.whenIdle(renderSearches);
  const searches = state.status.searches;
  // Website lists start closed, even when a website needs attention (the title
  // says so). The ones the user opened stay open across the periodic re-render.
  const openSearchSources = new Set(
    [...$("searches").querySelectorAll("details.search-sources[open]")].map((el) => el.dataset.searchSources),
  );
  $("searches").innerHTML = searches.length
    ? searches
        .map((s) => {
          // Placeholder sources always report an error; only real breakage is orange.
          const broken = s.source_statuses.some((t) => t.error && !isUnavailable(t.source));
          const trackedStatuses = s.source_statuses.filter((t) => !isUnavailable(t.source));
          const health = trackedStatuses
            .map(
              (t) =>
                `<div class="search-health"><b>${sourceName(t.source)}</b> · ${!s.enabled ? "Paused" : isUnavailable(t.source) ? "Not available · no working integration yet" : t.error ? "Needs attention" : t.initialized ? "Watching" : "First scan pending"}<br>Last success: ${esc(date(t.last_success))} · ${t.last_count} matches · ${t.last_new} new alerts${t.last_duration_ms != null ? ` · ${(t.last_duration_ms / 1000).toFixed(2)}s scan` : ""}<br>${s.enabled ? `Next eligible check: ${esc(date(Math.max(t.next_check, state.status.sources.find((x) => x.source === t.source)?.next_request || 0)))}` : ""}${t.error && !isUnavailable(t.source) ? `<p class="search-error">${esc(t.error)}</p>` : ""}${s.enabled ? pacingDescription(t.source) : ""}</div>`,
            )
            .join("");
          const attention = s.enabled ? s.source_statuses.filter((t) => t.error && !isUnavailable(t.source)).length : 0;
          const websites = `<details class="search-sources" data-search-sources="${s.id}"${openSearchSources.has(String(s.id)) ? " open" : ""}><summary>Tracked websites <span class="muted">${trackedStatuses.length}</span>${attention ? `<span class="search-sources-alert">${attention} need${attention === 1 ? "s" : ""} attention</span>` : ""}</summary>${health}</details>`;
          return `<article class="search-card"><div class="search-card-head">${logo(s.sources[0])}<div><h3 translate="no">${esc(s.name)}</h3><span class="muted">${s.sources.length <= 3 ? s.sources.map(sourceName).join(" + ") : `${s.sources.length} websites · ${s.sources.filter((key) => employerCatalog[key]).length} company career sites`}</span></div><span class="badge ${!s.enabled ? "idle" : broken ? "warning" : ""}">${!s.enabled ? "Paused" : broken ? "Needs attention" : s.initialized ? "Watching" : "Starting"}</span></div><p class="search-detail"><b translate="no">${esc(s.keywords)}</b> · ${esc(s.location)} · ${esc(s.contract === "any" ? "Any contract" : s.contract)} · Every ${s.interval_seconds}s${s.sources.includes("linkedin") ? " (LinkedIn: shared schedule)" : ""}${s.exclude_keywords.length ? `<br>Excluding: ${esc(s.exclude_keywords.join(", "))}` : ""}${s.synonyms?.length ? `<br>Also matching: ${esc(s.synonyms.join(", "))}` : ""}</p>${websites}<button class="switch" type="button" role="switch" aria-checked="${s.telegram_alerts}" data-search-action="telegram" data-id="${s.id}" title="${s.telegram_alerts ? "New matches are sent to Telegram" : "New matches only appear on your radar"}"><span class="switch-track" aria-hidden="true"><span class="switch-knob"></span></span>Telegram alerts</button><div class="button-row"><button class="secondary" data-search-action="check" data-label="Check all websites" data-id="${s.id}" ${!s.enabled ? "disabled" : ""}>Check all websites</button><button class="secondary" data-search-action="toggle" data-id="${s.id}">${s.enabled ? "Pause" : "Resume"}</button><button class="text-button" data-search-action="edit" data-id="${s.id}">Edit</button><button class="text-button" data-search-action="delete" data-hold title="Hold to confirm" data-id="${s.id}">Remove</button></div></article>`;
        })
        .join("")
    : empty(
        "A focused search is a faster start.",
        "Choose your keyword and contract, then select the websites to monitor together.",
      );
  // A running check keeps its own button, so its bar carries on where it was.
  for (const [id, button] of checkRuns)
    $("searches").querySelector(`[data-search-action="check"][data-id="${id}"]`)?.replaceWith(button);
}
// "Check all websites" fills up as the scanner gets through the search's websites.
const checkRuns = new Map();
const CHECK_LIMIT_MS = 45000;
async function runCheck(id, button) {
  checkRuns.set(id, button);
  const bar = Motion.progress(button);
  try {
    await api(`searches/${id}/check`, { method: "POST" });
    toast("Check queued. Platform cooldowns still apply.");
    const started = Date.now();
    let left = 1, waiting = 0;
    while (left && Date.now() - started < CHECK_LIMIT_MS) {
      const status = await api("status");
      const search = status.searches.find((x) => x.id === id);
      if (!search) break;
      // LinkedIn has its own shared schedule, and a board that is cooling down
      // may take many minutes: neither is waited for.
      const expected = search.source_statuses.filter(
        ({ source }) =>
          source !== "linkedin" &&
          !isUnavailable(source) &&
          status.sources.find((x) => x.source === source)?.pacing_status !== "cooling_down",
      );
      waiting = search.source_statuses.filter(({ source }) => !isUnavailable(source)).length - expected.length;
      // The request sets next_check to 0; the scanner moves it on after each website.
      left = expected.filter((x) => !x.next_check).length;
      bar.set(expected.length ? 1 - left / expected.length : 1);
      if (left) await new Promise((resolve) => setTimeout(resolve, 2000));
    }
    await refresh();
    await bar.finish(left || waiting ? "✓ Check queued" : "✓ Checked");
  } catch (error) {
    toast(error.message, true);
    await bar.finish(button.dataset.label);
  } finally {
    checkRuns.delete(id);
  }
}
async function refresh() {
  if (state.refreshing) {
    state.refreshPending = true;
    return;
  }
  state.refreshing = true;
  const view = state.feedView;
  // First screen: show the copy the server keeps prepared, then the current one.
  const opening = !state.status;
  if (opening && state.token) Motion.showSkeleton();
  try {
    // On phones the filters are folded: say when one is hiding offers.
    $("filters-toggle").classList.toggle("in-use", Boolean($("source-filter").value || $("posted-filter").value));
    const params = new URLSearchParams({
      limit: String(JOBS_PER_PAGE),
      offset: String((state.page - 1) * JOBS_PER_PAGE),
    });
    params.set("sort", $("publication-sort").value);
    if ($("posted-filter").value) params.set("posted", $("posted-filter").value);
    if ($("source-filter").value)
      params.set("source", $("source-filter").value);
    if (state.filter === "history") params.set("include_unmatched", "true");
    else if (state.filter === "opened") params.set("opened", "true");
    else if (state.filter) params.set("status", state.filter);
    const query = searchText("job-query");
    if (query) params.set("q", query);
    if (opening) params.set("ready", "1");
    let total = 0;
    const [status, jobs] = await Promise.all([
      api(opening ? "status?ready=1" : "status"),
      api(`jobs?${params}`, {
        onResponse: (response) => {
          total = Number(response.headers.get("X-Total-Count")) || 0;
        },
      }),
    ]);
    const last = Math.max(1, Math.ceil(total / JOBS_PER_PAGE));
    if (state.page > last) {
      // The list shrank (filter, ban, undo) below the page we were on: show its last page.
      state.page = last;
      state.refreshPending = true;
    }
    state.status = status;
    state.jobs = jobs;
    state.total = total || jobs.length;
    renderStatus();
    renderJobs();
    // These offers answer an older tab or page: keep the cover for the next answer.
    if (view === state.feedView) Motion.revealContent();
    if (opening) state.refreshPending = true;
    maybeAutoGuide();
    await refreshBans();
    await refreshPriority();
    if (typeof refreshTracking === "function") await refreshTracking();
  } catch (error) {
    $("worker-label").textContent = error.message;
    $("worker-dot").classList.add("error");
    Motion.revealContent();
  } finally {
    state.refreshing = false;
    if (state.refreshPending) {
      state.refreshPending = false;
      void refresh();
    }
  }
}
// Boards that work today; employer sites and placeholders stay opt-in.
const workingBoards = () =>
  ["linkedin", "hellowork", "wttj", "francetravail", "polytech", "quirecrute", "stationf"].filter(
    (source) => !isUnavailable(source),
  );
function syncBoards() {
  $("search-all-boards").checked = workingBoards().every((key) => $(`search-${key}`).checked);
  // Placeholder sources are hidden unless an existing search still selects them.
  for (const source of (state.status?.unavailable_sources || []).filter((key) => !pausedReason(key)))
    $(`search-${source}`).closest("label").hidden = !$(`search-${source}`).checked;
}
let previewTimer, previewRun = 0;
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(runPreview, 400);
}
async function runPreview() {
  const config = searchConfig();
  const run = ++previewRun;
  if (!config.keywords || !config.sources.length) {
    $("search-preview").textContent = "";
    return;
  }
  try {
    const result = await api("searches/preview", { method: "POST", body: JSON.stringify(config) });
    if (run !== previewRun) return;
    $("search-preview").textContent = result.total
      ? `This search would have matched ${result.total} ${result.total === 1 ? "offer" : "offers"} seen in the last ${result.hours} h${result.possible ? ` (${result.possible} possible)` : ""}.`
      : `No offer seen in the last ${result.hours} h matches yet. New boards and wider keywords can help.`;
  } catch {
    if (run === previewRun) $("search-preview").textContent = "";
  }
}
function searchConfig() {
  const config = {};
  for (const field of ["name", "keywords", "location", "contract", "experience"])
    config[field] = $(`search-${field}`).value.trim();
  config.name ||= "Preview";
  config.sources = sources.filter((source) => $(`search-${source}`).checked);
  config.exclude_keywords = $("search-exclusions")
    .value.split(",")
    .map((x) => x.trim())
    .filter(Boolean);
  return config;
}
$("search-all-boards").addEventListener("change", () => {
  const on = $("search-all-boards").checked;
  for (const key of workingBoards()) $(`search-${key}`).checked = on;
  updateContractNote();
  schedulePreview();
});
$("search-templates").addEventListener("click", (event) => {
  const chip = event.target.closest("[data-template]");
  if (!chip) return;
  const [contract, keywords] = chip.dataset.template.split("|");
  $("search-contract").value = contract;
  $("search-keywords").value = keywords;
  $("search-name").value = `${keywords} · ${$("search-location").value.trim() || "France"} · ${contract}`;
  schedulePreview();
});
for (const id of ["search-keywords", "search-location", "search-contract", "search-exclusions"])
  $(id).addEventListener("input", schedulePreview);
function searchDialog(search = null) {
  $("search-form").reset();
  $("search-id").value = search?.id || "";
  $("search-dialog-title").textContent = search
    ? "Edit search"
    : "Create a search";
  for (const field of [
    "name",
    "keywords",
    "location",
    "contract",
    "experience",
  ]) {
    if (search) $(`search-${field}`).value = search[field];
  }
  $("search-interval").value = search?.interval_seconds || "60";
  $("search-exclusions").value = search?.exclude_keywords.join(", ") || "";
  $("search-synonyms").value = search?.synonyms?.join(", ") || "";
  $("search-enabled").checked = search?.enabled ?? true;
  for (const source of sources)
    $(`search-${source}`).checked = search
      ? search.sources.includes(source)
      : workingBoards().includes(source);
  $("employer-picker").open = false;
  $("employer-query").value = "";
  $("employer-query").dispatchEvent(new Event("input"));
  updateEmployerCount();
  updateContractNote();
  syncBoards();
  $("search-preview").textContent = "";
  $("search-dialog").showModal();
  schedulePreview();
}
function updateContractNote() {
  $("contract-note").textContent = $("search-linkedin").checked
    ? "LinkedIn uses French contract names as search keywords. Exact contract filtering is available on HelloWork."
    : "HelloWork applies native contract filters. Experience categories use the platform’s own filters.";
  $("linkedin-schedule-note").hidden = !$("search-linkedin").checked;
}
const calmScroll = () => (matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");
function showRadarDetails(open) {
  $("radar-details").hidden = !open;
  $("radar-more").setAttribute("aria-expanded", String(open));
}
document.addEventListener("click", async (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.auth) openAuth(button.dataset.auth);
  if (button.dataset.page) {
    page(button.dataset.page);
    if (button.dataset.page === "users") refreshUsers();
    if (button.dataset.page === "monitoring") {
      refreshMonitoring();
      refreshChecks(true);
      refreshOncall();
      Charts.openMonitoring(true);
    }
    if (button.dataset.page === "activity") {
      refreshActivity();
      Charts.openActivity();
    }
    if (button.dataset.page === "delivery") loadTelegramSettings();
    if (button.dataset.page === "performance") loadPerformance();
    if (button.dataset.page === "mcp") loadMcp();
  }
  if (button.hasAttribute("data-health-source")) {
    showRadarDetails(true);
    const key = button.dataset.healthSource;
    if (employerCatalog[key]) $("employer-connections-panel").open = true;
    const target = key
      ? document.querySelector(`.connection [data-source="${CSS.escape(key)}"]`)?.closest(".connection")
      : null;
    (target || $("radar-details")).scrollIntoView({ behavior: calmScroll(), block: "nearest" });
  }
  if (button.id === "filters-toggle")
    button.setAttribute("aria-expanded", String(button.getAttribute("aria-expanded") !== "true"));
  if (button.id === "radar-more") showRadarDetails($("radar-details").hidden);
  if (button.dataset.close) $(button.dataset.close).close();
  if (button.dataset.action === "new-search") searchDialog();
  if (button.dataset.action === "setup") $("setup-dialog").showModal();
  if (button.dataset.action === "guide") openGuide(0);
  if (button.dataset.action === "telegram") {
    page("delivery");
    loadTelegramSettings();
  }
  if (button.hasAttribute("data-status")) {
    state.filter = button.dataset.status;
    document
      .querySelectorAll("[data-status]")
      .forEach((el) => el.classList.toggle("active", el === button));
    await changeFeed();
  }
  if (button.dataset.searchAction) {
    const s = state.status.searches.find(
      (x) => x.id === Number(button.dataset.id),
    );
    if (!s) return;
    const action = button.dataset.searchAction;
    if (action === "edit") {
      searchDialog(s);
      return;
    }
    if (action === "check") {
      await runCheck(s.id, button);
      return;
    }
    button.disabled = true;
    try {
      if (action === "delete") {
        await api(`searches/${s.id}`, { method: "DELETE" });
        toast("Search removed. Discovered jobs are kept.");
      }
      if (action === "telegram") {
        const enabled = !s.telegram_alerts;
        button.setAttribute("aria-checked", String(enabled));
        try {
          await api(`searches/${s.id}/telegram`, {
            method: "PUT",
            body: JSON.stringify({ enabled }),
          });
        } catch (error) {
          button.setAttribute("aria-checked", String(!enabled));
          throw error;
        }
        toast(
          enabled
            ? "Telegram alerts on for this search."
            : "Telegram alerts off. New matches still appear on your radar.",
        );
      }
      if (action === "toggle") {
        await api(`searches/${s.id}`, {
          method: "PUT",
          body: JSON.stringify({ ...s, enabled: !s.enabled }),
        });
        toast(s.enabled ? "Search paused." : "Search resumed.");
      }
      await refresh();
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  }
});
for (const source of sources)
  $(`search-${source}`).addEventListener("change", () => {
    updateContractNote();
    updateEmployerCount();
    $("search-all-boards").checked = workingBoards().every((key) => $(`search-${key}`).checked);
    schedulePreview();
  });
$("search-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const config = {};
  for (const field of [
    "name",
    "keywords",
    "location",
    "contract",
    "experience",
  ])
    config[field] = $(`search-${field}`).value.trim();
  config.sources = sources.filter((source) => $(`search-${source}`).checked);
  if (!config.sources.length) {
    toast("Select at least one website.", true);
    return;
  }
  config.exclude_keywords = $("search-exclusions")
    .value.split(",")
    .map((x) => x.trim())
    .filter(Boolean);
  config.synonyms = $("search-synonyms")
    .value.split(",")
    .map((x) => x.trim())
    .filter(Boolean);
  config.interval_seconds = Number($("search-interval").value);
  config.enabled = $("search-enabled").checked;
  const id = $("search-id").value;
  $("save-search").disabled = true;
  try {
    await api(id ? `searches/${id}` : "searches", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(config),
    });
    $("search-dialog").close();
    toast(
      id
        ? "Search updated."
        : "Search saved. Your first matches will be sent to Telegram.",
    );
    await refresh();
  } catch (error) {
    toast(error.message, true);
  } finally {
    $("save-search").disabled = false;
  }
});
async function loadTelegramSettings() {
  const form = $("telegram-settings-form");
  form.setAttribute("aria-busy", "true");
  for (const control of form.elements) control.disabled = true;
  try {
    const settings = await api("telegram/settings");
    $("telegram-chat-id").value = settings.chat_id || "";
    $("telegram-token").value = "";
    $("telegram-token").placeholder = settings.configured
      ? "Token saved · leave blank to keep it"
      : "Paste your bot token from BotFather";
  } catch (error) {
    toast(error.message, true);
  } finally {
    for (const control of form.elements) control.disabled = false;
    form.setAttribute("aria-busy", "false");
  }
}
// Service health events for administrators. Users' Telegram chats get offers only.
const severityBadge = {
  critical: ["Problem", "warning"],
  warning: ["Attention", "warning"],
  ok: ["Recovered", ""],
  info: ["Info", "idle"],
};
async function refreshMonitoring() {
  try {
    const result = await api("monitoring/events?limit=200");
    $("monitoring-incidents").innerHTML = result.open_incidents.length
      ? `<p class="search-error">Open now: ${result.open_incidents
          .map(
            (x) =>
              `${esc(sourceName(x.source))} (${x.kind === "failing" ? "failing" : "stalled"} since ${esc(date(x.since))})`,
          )
          .join(", ")}</p>`
      : '<p class="muted">No open incidents. Every monitored source is working.</p>';
    $("monitoring-events").innerHTML = result.events.length
      ? result.events
          .map((event) => {
            const badge = severityBadge[event.severity] || ["Info", "idle"];
            return `<article class="job monitor-event"><div class="job-main"><h3>${esc(event.title)}</h3><p class="muted event-detail">${esc(event.detail)}</p></div><div class="job-right"><span class="badge ${badge[1]}">${badge[0]}</span><small>${esc(date(event.created_at))}</small></div></article>`;
          })
          .join("")
      : '<p class="muted">No events yet. Failures, recoveries and the daily summary will appear here.</p>';
  } catch (error) {
    toast(error.message, true);
  }
}
// Phone paging (ntfy) and Claude's diagnosis, administrators only.
async function refreshOncall() {
  try {
    const o = await api("admin/oncall");
    const d = o.diagnosis;
    const diagnosisText = !d.switched_on
      ? "switched off on the server (CLAUDE_DIAGNOSIS=off)"
      : !d.admin_switch
        ? "off (turned off below): nothing is sent to Claude"
        : !d.key_configured
        ? "off: no API key on the server yet"
        : `on (${esc(d.model)}), ${d.used_today} of ${d.daily_cap} used today`;
    const open = o.open.length
      ? `<p class="search-error">Paging now: ${o.open
          .map((x) => `${esc(x.title)} since ${esc(date(x.since))} (${x.pages} pages)`)
          .join(", ")}</p>`
      : "";
    $("oncall-status").innerHTML = `${open}<ul class="oncall-facts">
      <li><strong>Paging:</strong> ${o.paging ? "on" : "off (PAGING=off)"}</li>
      <li><strong>Subscribe in the ntfy app to:</strong> <code>${esc(o.topic)}</code>
        (server ${esc(o.ntfy_url)}) · <a href="${esc(o.subscribe_url)}" target="_blank" rel="noopener">open</a>.
        Keep this name private: anyone who knows it can read your pages.</li>
      <li><strong>Claude diagnosis:</strong> ${diagnosisText}</li>
      <li><strong>Self-healing:</strong> ${o.self_heal ? "on" : "off"} · <strong>Pushes today:</strong> ${o.pushes_today}</li>
    </ul>`;
    $("oncall-test").disabled = !o.paging;
    $("diagnosis-switch").checked = d.switched_on && d.admin_switch;
    $("diagnosis-switch").disabled = !d.switched_on;
  } catch (error) {
    $("oncall-status").textContent = error.message;
  }
}
$("diagnosis-switch").addEventListener("change", async (event) => {
  const box = event.target;
  const enabled = box.checked;
  box.disabled = true;
  try {
    await api("admin/oncall/diagnosis", {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
    toast(enabled ? "Claude analysis turned on" : "Claude analysis turned off: no tokens will be used");
  } catch (error) {
    box.checked = !enabled;
    toast(error.message, true);
  } finally {
    refreshOncall();
    refreshMonitoring();
  }
});
$("oncall-test").addEventListener("click", async () => {
  $("oncall-test").disabled = true;
  try {
    const result = await api("admin/oncall/test", { method: "POST" });
    toast(result.detail);
    refreshOncall();
  } catch (error) {
    toast(error.message, true);
  } finally {
    $("oncall-test").disabled = false;
  }
});
$("monitoring-refresh").addEventListener("click", () => {
  refreshMonitoring();
  refreshChecks();
  refreshOncall();
  Charts.openMonitoring();
});
// Check history: every request to every board, for investigating outages.
const BIG_THREE = ["linkedin", "jobteaser", "hellowork"];
let checksSource = null;
let checksHours = 24;
const pct = (value) => (value == null ? "—" : `${Math.round(value * 1000) / 10}%`);
const secs = (value) => (value == null ? "—" : duration(value * 1000));
// `ready`: show the copy the server keeps prepared at once, then the current numbers.
async function refreshChecks(ready = false) {
  try {
    const data = await api(`admin/source-checks?hours=${checksHours}${ready ? "&ready=1" : ""}`);
    const rows = [...data.sources].sort(
      (a, b) =>
        (BIG_THREE.includes(b.source) - BIG_THREE.includes(a.source)) ||
        b.down_seconds - a.down_seconds,
    );
    $("checks-rows").innerHTML = rows.length
      ? rows
          .map((r) => {
            const bad = r.down_seconds > 0 || r.success_rate < 0.9;
            return `<tr class="checks-row${r.source === checksSource ? " selected" : ""}" data-checks-source="${esc(r.source)}" tabindex="0"><th scope="row">${BIG_THREE.includes(r.source) ? "★ " : ""}${esc(sourceName(r.source))}</th><td>${r.checks}</td><td><span class="badge ${bad ? "warning" : ""}">${pct(r.success_rate)}</span></td><td>${r.rate_limited || "—"}</td><td>${r.blocked || "—"}</td><td>${r.error || "—"}</td><td>${secs(r.avg_seconds_between_ok)}</td><td>${secs(r.max_seconds_without_ok)}</td><td>${r.down_seconds ? secs(r.down_seconds) : "—"}</td><td>${r.new}</td></tr>`;
          })
          .join("")
      : '<tr><td colspan="10" class="muted">No checks recorded yet. They appear as soon as the scanner runs.</td></tr>';
    if (ready) return refreshChecks();
    if (checksSource) await showChecks(checksSource);
  } catch (error) {
    toast(error.message, true);
  }
}
async function showChecks(source) {
  checksSource = source;
  const hours = Math.max(96, checksHours);
  // The same window as the table above it, whose report the server still has at hand.
  const period = checksHours > 24 ? `${checksHours / 24} days` : `${checksHours} h`;
  const data = await api(`admin/source-checks/${encodeURIComponent(source)}?hours=${hours}&limit=60&report=${checksHours}`);
  const s = data.summary;
  const outages = s?.outages?.length
    ? `<ul>${s.outages
        .map(
          (o) =>
            `<li>${esc(date(o.from))} → ${o.ongoing ? "<strong>still down</strong>" : esc(date(o.to))}: ${secs(o.seconds)} without a successful scan</li>`,
        )
        .join("")}</ul>`
    : '<p class="muted">No gap over 10 minutes in this window.</p>';
  const errors = s?.top_errors?.length
    ? `<ul>${s.top_errors.map(([e, n]) => `<li>${n} × ${esc(e)}</li>`).join("")}</ul>`
    : "";
  const hourly = data.hourly
    .slice(-96)
    .map((h) => {
      const total = h.ok + h.rate_limited + h.blocked + h.error;
      const share = total ? h.ok / total : 0;
      const tone = !total ? "idle" : share >= 0.9 ? "ok" : share > 0 ? "partial" : "down";
      return `<span class="check-hour ${tone}" title="${esc(date(h.hour))}: ${h.ok}/${total} ok, ${h.rate_limited} × 429, ${h.blocked} blocked, ${h.error} errors, ${h.new} new"></span>`;
    })
    .join("");
  const log = data.checks
    .map(
      (c) =>
        `<tr><td>${esc(date(c.at))}</td><td>${c.search_id ?? "—"}${c.page > 1 ? ` <small>p${c.page}</small>` : ""}</td><td><span class="badge ${c.outcome === "ok" ? "" : "warning"}">${esc(c.outcome.replace("_", " "))}</span></td><td>${c.status_code ?? "—"}</td><td>${c.duration_ms == null ? "—" : duration(c.duration_ms)}</td><td>${c.fetched ?? "—"}</td><td>${c.new ?? "—"}</td><td class="muted">${esc(c.error || "")}</td></tr>`,
    )
    .join("");
  $("checks-detail").innerHTML = `<article class="checks-detail"><h3>${esc(sourceName(source))}: last ${hours / 24} days</h3><div class="check-hours" aria-label="One square per hour, oldest first">${hourly || '<span class="muted">No hourly data yet.</span>'}</div><h4>Periods without a successful scan, last ${period}</h4>${outages}${errors ? `<h4>Most frequent errors, last ${period}</h4>${errors}` : ""}<h4>Latest checks</h4><div class="table-wrap"><table class="performance"><thead><tr><th>When</th><th>Search</th><th>Result</th><th>HTTP</th><th>Took</th><th>Offers</th><th>New</th><th>Error</th></tr></thead><tbody>${log || '<tr><td colspan="8" class="muted">None yet.</td></tr>'}</tbody></table></div></article>`;
  document.querySelectorAll(".checks-row").forEach((row) => {
    row.classList.toggle("selected", row.dataset.checksSource === source);
  });
}
document.addEventListener("click", (event) => {
  const row = event.target.closest("[data-checks-source]");
  if (row) showChecks(row.dataset.checksSource).catch((e) => toast(e.message, true));
});
document.addEventListener("keydown", (event) => {
  const row = event.target.closest?.("[data-checks-source]");
  if (row && event.key === "Enter") showChecks(row.dataset.checksSource).catch((e) => toast(e.message, true));
});
// Account usage for administrators: who signs in, what they search, what they open.
const activityLabels = {
  login: "Signed in",
  register: "Created an account",
  logout: "Signed out",
  password_changed: "Changed password",
  password_reset_sent: "Was emailed a password reset link",
  password_reset_failed: "Reset email could not be sent",
  password_reset: "Reset a forgotten password",
  search_created: "Created a search",
  search_updated: "Edited a search",
  search_deleted: "Deleted a search",
  search_checked: "Asked for a check now",
  search_alerts_on: "Turned Telegram alerts on for a search",
  search_alerts_off: "Turned Telegram alerts off for a search",
  feed_query: "Searched the feed",
  opened: "Opened an offer",
  applied: "Marked as applied",
  unapplied: "Unmarked applied",
  tracking_added: "Added to tracking",
  telegram_connected: "Connected Telegram",
  telegram_removed: "Removed Telegram",
  priority_added: "Starred a company",
  recruiter_blocked: "Blocked a recruiter",
  automation_key_created: "Created an automation key",
  automation_key_replaced: "Replaced the automation key",
  automation_key_revoked: "Revoked the automation key",
  automation_first_use: "First automation use",
};
function automationCell(use) {
  if (!use.last_used) return use.has_key ? "Key created, not used" : "—";
  return `${age(use.last_used)} · ${use.changes} ${use.changes === 1 ? "change" : "changes"}${use.has_key ? "" : " · no key now"}`;
}
let activityUser = null;
function activityText(event) {
  const d = event.detail || {};
  if (event.kind === "login" || event.kind === "register") return d.device || "";
  if (event.kind === "feed_query")
    return `“${d.query}”${d.results != null ? ` · ${d.results} results` : ""}`;
  if (event.kind.startsWith("search_"))
    return [d.name, d.keywords && `“${d.keywords}”`, d.location, d.contract !== "any" && d.contract,
      (d.sources || []).map(sourceName).join(", ")]
      .filter(Boolean)
      .join(" · ");
  if (d.title) return `${d.title} · ${d.company || ""}${d.source ? ` (${sourceName(d.source)})` : ""}`;
  return d.company || "";
}
async function refreshActivity() {
  try {
    const data = await api("admin/activity");
    const t = data.totals;
    $("activity-kpis").innerHTML = [
      [t.accounts, "Accounts"],
      [t.active_today, "Active today"],
      [t.active_7d, "Active in 7 days"],
      [t.logins_7d, "Sign-ins in 7 days"],
      [t.automation_users, "Used automation"],
    ]
      .map(([n, label]) => `<article class="kpi"><strong>${n}</strong><span>${label}</span></article>`)
      .join("");
    $("activity-rows").innerHTML = data.accounts
      .map((a) => {
        const seen = a.last_seen || a.last_login;
        return `<tr class="activity-row${a.id === activityUser ? " selected" : ""}${a.active ? "" : " unavailable"}" data-activity-user="${a.id}" tabindex="0"><th scope="row"><span translate="no">${esc(a.username)}</span>${a.role === "admin" ? ' <small>admin</small>' : ""}${a.active ? "" : " <small>disabled</small>"}${a.telegram_configured ? "" : ' <small title="No Telegram bot configured">no Telegram</small>'}</th><td>${seen ? esc(age(seen)) : "Never"}</td><td>${a.logins_30d}</td><td>${a.active_days_30d}</td><td title="${esc(a.search_keywords.join(", "))}">${a.searches_enabled}/${a.searches_total}</td><td>${a.alerts_sent_30d}</td><td>${a.opened_total}</td><td>${a.applied_total}</td><td>${a.median_alert_to_open_s == null ? "—" : duration(a.median_alert_to_open_s * 1000)}</td><td>${esc(automationCell(a.automation))}</td></tr>`;
      })
      .join("");
    if (activityUser) await loadActivityUser(activityUser);
  } catch (error) {
    toast(error.message, true);
  }
}
async function loadActivityUser(id) {
  activityUser = id;
  document
    .querySelectorAll("[data-activity-user]")
    .forEach((row) => row.classList.toggle("selected", Number(row.dataset.activityUser) === id));
  try {
    const data = await api(`admin/activity/${id}`);
    const a = data.account;
    const searches = data.searches.length
      ? data.searches
          .map(
            (s) =>
              `<li><b translate="no">${esc(s.keywords)}</b> <span class="muted">· ${esc(s.location)}${s.contract !== "any" ? ` · ${esc(s.contract)}` : ""} · ${esc(s.sources.map(sourceName).join(", "))}${s.synonyms.length ? ` · also: ${esc(s.synonyms.join(", "))}` : ""}${s.enabled ? "" : " · paused"}</span></li>`,
          )
          .join("")
      : '<li class="muted">No saved searches.</li>';
    const opened = data.opened.length
      ? data.opened
          .map(
            (o) =>
              `<li><span translate="no">${esc(o.title)} · ${esc(o.company)}</span> <span class="muted">· ${esc(sourceName(o.source))} · opened ${esc(age(o.opened_at))}${o.sent_at && o.opened_at >= o.sent_at ? ` (${duration((o.opened_at - o.sent_at) * 1000)} after alert)` : ""}</span>${o.applied ? ' <span class="badge">Applied</span>' : ""}</li>`,
          )
          .join("")
      : '<li class="muted">No offers opened yet.</li>';
    const events = data.events.length
      ? data.events
          .map(
            (e) =>
              `<li><small>${esc(date(e.created_at))}</small> <b>${esc(activityLabels[e.kind] || e.kind)}</b> <span class="muted" translate="no">${esc(activityText(e))}</span></li>`,
          )
          .join("")
      : '<li class="muted">No activity recorded yet.</li>';
    $("activity-detail").innerHTML = `<section class="activity-detail"><div class="heading-row"><div><p class="eyebrow">ACCOUNT</p><h2 translate="no">${esc(a.username)}</h2><p class="muted">Joined ${esc(date(a.created_at))} · ${a.logins_total} sign-ins · ${a.active_minutes_7d} active min in 7 days · ${a.opened_not_applied} opened, not applied · ${a.tracked_total} tracked · ${a.offers_found_30d} offers found in 30 days</p></div></div><div class="viz-card" id="account-days"></div><div class="activity-columns"><div><h3>What they search for</h3><ul class="activity-list">${searches}</ul><h3>Offers opened</h3><ul class="activity-list">${opened}</ul></div><div><h3>Timeline</h3><ul class="activity-list timeline">${events}</ul></div></div></section>`;
    Charts.accountDays($("account-days"), data.daily);
  } catch (error) {
    toast(error.message, true);
  }
}
$("activity-refresh").addEventListener("click", () => {
  refreshActivity();
  Charts.openActivity();
});
document.addEventListener("click", (event) => {
  const row = event.target.closest("[data-activity-user]");
  if (row) loadActivityUser(Number(row.dataset.activityUser));
});
document.addEventListener("keydown", (event) => {
  const row = event.target.closest?.("[data-activity-user]");
  if (row && (event.key === "Enter" || event.key === " ")) {
    event.preventDefault();
    loadActivityUser(Number(row.dataset.activityUser));
  }
});
async function refreshUsers() {
  try {
    const users = await api("users");
    $("user-list").innerHTML = users
      .map(
        (user) =>
          `<article class="job account-card"><div class="job-main"><h3>${esc(user.username)} ${user.id === state.user?.id ? "(you)" : ""}</h3><p class="muted">${esc(user.role)} · ${user.active ? "Active" : "Disabled"}</p></div>${user.id === state.user?.id ? "" : `<button class="secondary" data-user-active="${user.id}" data-active="${user.active ? "false" : "true"}">${user.active ? "Disable" : "Enable"}</button>`}</article>`,
      )
      .join("");
  } catch (error) {
    toast(error.message, true);
  }
}
$("auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("auth-error").textContent = "";
  try {
    const result = await api("auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: $("login-username").value.trim(),
        password: $("login-password").value,
      }),
    });
    state.token = result.token;
    state.user = result.user;
    sessionStorage.setItem("jw-token", state.token);
    $("login-password").value = "";
    $("auth-dialog").close();
    showSignedIn(true);
    await refresh();
  } catch (error) {
    $("auth-error").textContent = error.message;
  }
});
function authView(id) {
  for (const form of $("auth-dialog").querySelectorAll("form"))
    form.classList.toggle("hidden", form.id !== id);
}
$("show-register").addEventListener("click", () => authView("register-form"));
$("show-login").addEventListener("click", () => authView("auth-form"));
$("auth-dialog").addEventListener("click", (event) => {
  const button = event.target.closest("[data-auth-view]");
  if (button) authView(button.dataset.authView);
});
document.addEventListener("click", (event) => {
  if (event.target.closest("[data-privacy]")) $("privacy-dialog").showModal();
});
$("show-forgot").addEventListener("click", () => {
  const typed = $("login-username").value.trim();
  if (typed.includes("@")) $("forgot-email").value = typed;
  $("forgot-sent").textContent = $("forgot-error").textContent = "";
  authView("forgot-form");
});
$("forgot-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("forgot-sent").textContent = $("forgot-error").textContent = "";
  try {
    await api("auth/forgot-password", {
      method: "POST",
      body: JSON.stringify({
        email: $("forgot-email").value.trim(),
        language: document.documentElement.lang === "fr" ? "fr" : "en",
      }),
    });
    $("forgot-sent").textContent =
      "If an account uses this email, a reset link is on its way. Check your spam folder too.";
  } catch (error) {
    $("forgot-error").textContent = error.message;
  }
});
// Opened from a reset email: the one-time token is after "#", which browsers never send.
let resetToken = "";
function openResetLink() {
  const match = location.hash.match(/^#reset=([\w-]+)$/);
  if (!match) return;
  resetToken = match[1];
  history.replaceState(null, "", location.pathname + location.search);
  $("reset-form").reset();
  $("reset-error").textContent = "";
  openAuth("reset-form");
}
window.addEventListener("hashchange", openResetLink);
openResetLink();
$("reset-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("reset-error").textContent = "";
  try {
    if ($("reset-password").value !== $("reset-confirm").value)
      throw new Error("The two passwords don’t match.");
    await api("auth/reset-password", {
      method: "POST",
      body: JSON.stringify({ token: resetToken, new_password: $("reset-password").value }),
    });
    resetToken = "";
    sessionStorage.removeItem("jw-token");
    state.token = "";
    $("reset-form").reset();
    showSignedIn(false);
    openAuth();
    toast("Password changed. Sign in with your new password.");
  } catch (error) {
    $("reset-error").textContent = error.message;
  }
});
$("register-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("register-error").textContent = "";
  try {
    const result = await api("auth/register", {
      method: "POST",
      body: (() => {
        if ($("register-password").value !== $("register-confirm").value)
          throw new Error("The two passwords don’t match.");
        return JSON.stringify({
          email: $("register-email").value.trim(),
          password: $("register-password").value,
          privacy_accepted: $("register-privacy").checked,
        });
      })(),
    });
    state.token = result.token;
    state.user = result.user;
    sessionStorage.setItem("jw-token", state.token);
    $("register-form").reset();
    $("auth-dialog").close();
    authView("auth-form");
    showSignedIn(true);
    await refresh();
    openGuide(0);
  } catch (error) {
    $("register-error").textContent = error.message;
  }
});
$("user-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("users", {
      method: "POST",
      body: JSON.stringify({
        username: $("new-username").value.trim(),
        password: $("new-password").value,
      }),
    });
    $("user-form").reset();
    toast(
      "Account created. Share its username and temporary password securely.",
    );
    await refreshUsers();
  } catch (error) {
    toast(error.message, true);
  }
});
$("telegram-settings-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const settings = await api("telegram/settings", {
      method: "PUT",
      body: JSON.stringify({
        bot_token: $("telegram-token").value,
        chat_id: $("telegram-chat-id").value,
      }),
    });
    $("telegram-token").value = "";
    if (state.status) {
      state.status.telegram_configured = settings.configured;
      renderStatus();
    }
    toast("Your Telegram bot is saved for this account.");
    await refresh();
  } catch (error) {
    toast(error.message, true);
  }
});
$("disconnect-telegram").addEventListener("click", async () => {
  try {
    await api("telegram/settings", { method: "DELETE" });
    $("telegram-settings-form").reset();
    toast("Telegram disconnected for this account.");
    await refresh();
  } catch (error) {
    toast(error.message, true);
  }
});
$("user-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-user-active]");
  if (!button) return;
  try {
    await api(
      `users/${button.dataset.userActive}/active?active=${button.dataset.active}`,
      {
        method: "PATCH",
      },
    );
    await refreshUsers();
  } catch (error) {
    toast(error.message, true);
  }
});
$("change-password").addEventListener("click", () =>
  $("password-dialog").showModal(),
);
for (const button of document.querySelectorAll("[data-theme-toggle]"))
  button.addEventListener("click", () => {
    const theme = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    localStorage.setItem(themePreferenceKey, theme);
    setTheme(theme);
  });
$("password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("auth/password", {
      method: "PUT",
      body: JSON.stringify({
        current_password: $("current-password").value,
        new_password: $("replacement-password").value,
      }),
    });
    sessionStorage.removeItem("jw-token");
    state.token = "";
    $("password-form").reset();
    showSignedIn(false);
    openAuth();
    toast("Password changed. Sign in with your new password.");
  } catch (error) {
    toast(error.message, true);
  }
});
$("logout").addEventListener("click", async () => {
  try {
    await api("auth/logout", { method: "POST" });
  } finally {
    sessionStorage.removeItem("jw-token");
    state.token = "";
    state.user = null;
    clearTrackingWorkspace();
    showSignedIn(false);
  }
});
$("source-filter").addEventListener("change", changeFeed);
$("publication-sort").addEventListener("change", changeFeed);
$("posted-filter").addEventListener("change", () => {
  // The date filter uses the publication date, so list by that date too (LinkedIn
  // does the same); otherwise the page looks out of order against the filter.
  if ($("posted-filter").value && $("publication-sort").value === "discovered_desc")
    $("publication-sort").value = "published_desc";
  return changeFeed();
});
let queryTimer;
$("job-query").addEventListener("input", () => {
  clearTimeout(queryTimer);
  queryTimer = setTimeout(resetJobsPage, 250);
});
$("jobs-pager").addEventListener("click", (event) => {
  const button = event.target.closest("[data-jobs-page]");
  if (button && !button.disabled) goToJobsPage(Number(button.dataset.jobsPage));
});
for (const [id, route, message] of [
  ["test-telegram", "telegram/test", "Test message sent. Check Telegram."],
  ["retry-telegram", "telegram/retry", "Failed alerts queued for retry."],
])
  $(id).addEventListener("click", async () => {
    $(id).disabled = true;
    try {
      await api(route, { method: "POST" });
      toast(message);
      await refresh();
    } catch (error) {
      toast(error.message, true);
    } finally {
      $(id).disabled = false;
    }
  });
if ("serviceWorker" in navigator)
  navigator.serviceWorker.register("/sw.js").catch(() => {});
if (state.token) refresh();
else if (knownVisitor() && !$("auth-dialog").open) openAuth();
setInterval(() => {
  if (state.token && !document.hidden && !$("auth-dialog").open) refresh();
}, 5000);

let applicationKey = null;
document.addEventListener("click", async (event) => {
  const link = event.target.closest("[data-job-open]");
  if (link && link.getAttribute("href") !== "#") {
    const job = state.jobs.find((item) => item.key === link.dataset.jobOpen);
    if (job && !job.opened_at) {
      job.opened_at = Date.now() / 1000;
      api(`jobs/${encodeURIComponent(job.key)}/opened`, { method: "POST" }).catch(() => {});
    }
    if (job && !job.applied) {
      applicationKey = job.key;
      $("application-job").textContent = `${job.title} · ${job.company}`;
      if (!$("application-dialog").open) $("application-dialog").showModal();
    }
  }
  const undo = event.target.closest("[data-job-undo]");
  if (undo) await saveApplication(undo.dataset.jobUndo, false);
  const relevant = event.target.closest("[data-relevant]");
  if (relevant) await showTermSuggestions(relevant.dataset.relevant);
  const addTerm = event.target.closest("[data-add-term]");
  if (addTerm) await addSearchTerm(addTerm);
});
// Feedback loop: a relevant near miss or possible match suggests its title words
// as new "Also match" terms for the searches that found it.
async function showTermSuggestions(key) {
  const box = document.querySelector(
    `[data-suggestions-for="${CSS.escape(key)}"]`,
  );
  if (!box) return;
  try {
    const result = await api(`jobs/${encodeURIComponent(key)}/term-suggestions`);
    box.innerHTML = result.searches.length
      ? result.searches
          .map(
            (s) =>
              `<p>Add to <b>${esc(s.search)}</b>: ${s.terms
                .map(
                  (term) =>
                    `<button class="chip" data-add-term="${esc(term)}" data-search-id="${s.search_id}">+ ${esc(term)}</button>`,
                )
                .join(" ")}</p>`,
          )
          .join("")
      : '<p class="muted">Your searches already cover every word in this title.</p>';
  } catch (error) {
    toast(error.message, true);
  }
}
async function addSearchTerm(button) {
  button.disabled = true;
  try {
    await api(`searches/${button.dataset.searchId}/synonyms`, {
      method: "POST",
      body: JSON.stringify({ terms: [button.dataset.addTerm] }),
    });
    button.textContent = `✓ ${button.dataset.addTerm}`;
    toast("Term added. Matching offers will be alerted from the next scan.");
  } catch (error) {
    button.disabled = false;
    toast(error.message, true);
  }
}
async function saveApplication(key, applied) {
  try {
    await api(`jobs/${encodeURIComponent(key)}/application`, {
      method: "PATCH",
      body: JSON.stringify({ applied }),
    });
    const job = state.jobs.find((item) => item.key === key);
    if (job) {
      job.applied = applied;
      if (!applied) job.tracked = false;
    }
    renderJobs();
    toast(
      applied
        ? "Marked as applied."
        : "Marked as not applied and removed from tracking.",
    );
    if (!applied) await refreshTracking();
    return true;
  } catch (error) {
    toast(error.message, true);
    return false;
  }
}
for (const [id, applied] of [
  ["application-yes", true],
  ["application-no", false],
]) {
  $(id).addEventListener("click", async () => {
    $("application-yes").disabled = $("application-no").disabled = true;
    const key = applicationKey;
    if (await saveApplication(key, applied)) {
      $("application-dialog").close();
      if (applied) showTrackingPrompt(key, true);
    }
    $("application-yes").disabled = $("application-no").disabled = false;
  });
}

async function refreshBans() {
  const bans = await api("recruiter-bans");
  $("banned-recruiters").innerHTML = bans.length
    ? bans
        .map(
          (b) =>
            `<article class="job"><div class="job-main"><h3>${esc(b.name)}</h3><p class="muted">Excluded from every search</p></div><button class="secondary" data-unban="${esc(b.name)}">Remove ban</button></article>`,
        )
        .join("")
    : '<p class="muted">No blocked recruiters.</p>';
}
async function banRecruiter(name) {
  await api("recruiter-bans", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
  toast("Recruiter blocked across all searches.");
  await refresh();
}
$("ban-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await banRecruiter($("ban-name").value);
    $("ban-form").reset();
  } catch (error) {
    toast(error.message, true);
  }
});
$("application-ban").addEventListener("click", async () => {
  const job = state.jobs.find((j) => j.key === applicationKey);
  if (!job) return;
  $("application-ban").disabled = true;
  try {
    await banRecruiter(job.company);
    $("application-dialog").close();
  } catch (error) {
    $("application-dialog").close();
    toast(
      `Can't ban this recruiter: ${error.message.replace(/^name:\s*/i, "")}`,
      true,
    );
  } finally {
    $("application-ban").disabled = false;
  }
});
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-unban]");
  if (!button) return;
  try {
    await api(`recruiter-bans/${encodeURIComponent(button.dataset.unban)}`, {
      method: "DELETE",
    });
    await refresh();
    toast("Recruiter allowed again.");
  } catch (error) {
    toast(error.message, true);
  }
});

async function loadPerformance() {
  try {
    const data = await api("source-performance");
    const delay = (seconds) => (seconds == null ? "—" : duration(seconds * 1000));
    $("performance-rows").innerHTML = data.sources.length
      ? data.sources
          .map((row) => {
            const unavailable = isUnavailable(row.source);
            const now = !row.searches
              ? ["Not watched", "idle"]
              : unavailable
                ? [pausedReason(row.source) ? "Paused" : "Not available", "idle"]
                : row.failing
                  ? ["Failing", "warning"]
                  : ["OK", ""];
            return `<tr class="${unavailable ? "unavailable" : ""}"><th scope="row">${esc(sourceName(row.source))}</th><td>${row.offers_per_day}</td><td>${delay(row.median_publish_to_alert_s)}${row.timed_alerts ? ` <small>(${row.timed_alerts})</small>` : ""}</td><td>${delay(row.median_found_to_alert_s)}</td><td>${row.duplicates || "—"}</td><td>${row.last_success ? esc(age(row.last_success)) : "—"}</td><td><span class="badge ${now[1]}" title="${esc(row.error || "")}">${now[0]}</span></td></tr>`;
          })
          .join("")
      : '<tr><td colspan="7" class="muted">No board has been watched yet.</td></tr>';
  } catch (error) {
    toast(error.message, true);
  }
}
async function refreshPriority() {
  const companies = await api("priority-companies");
  $("priority-count").textContent = companies.length;
  $("priority-companies").innerHTML = companies.length
    ? companies
        .map(
          (c) =>
            `<article class="job"><div class="job-main"><h3>★ ${esc(c.name)}</h3><p class="muted">Starred, first in the alert queue, pinned in Telegram</p></div><button class="secondary" data-priority-company="${esc(c.name)}" data-priority-on="1">Remove</button></article>`,
        )
        .join("")
    : '<p class="muted">No priority companies yet. Use the ☆ next to a company in the feed, or add one here.</p>';
}
$("priority-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("priority-companies", {
      method: "POST",
      body: JSON.stringify({ name: $("priority-name").value }),
    });
    $("priority-form").reset();
    toast("Priority company added.");
    await refresh();
  } catch (error) {
    toast(error.message.replace(/^name:\s*/i, ""), true);
  }
});
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-priority-company]");
  if (!button) return;
  const name = button.dataset.priorityCompany;
  const on = Boolean(button.dataset.priorityOn);
  button.disabled = true;
  try {
    if (on)
      await api(`priority-companies/${encodeURIComponent(name)}`, { method: "DELETE" });
    else
      await api("priority-companies", { method: "POST", body: JSON.stringify({ name }) });
    toast(on ? "No longer a priority company." : `${name} is now a priority company.`);
    await refresh();
  } catch (error) {
    toast(error.message.replace(/^name:\s*/i, ""), true);
  } finally {
    button.disabled = false;
  }
});


// Company name suggestions for Priority companies and Blocked recruiters.
let suggestTimer;
async function suggestCompanies(input) {
  try {
    const names = await api(`company-suggestions?q=${encodeURIComponent(input.value.trim())}`);
    const taken = new Set(
      [...document.querySelectorAll(input.id === "ban-name" ? "[data-unban]" : "#priority-companies [data-priority-company]")].map(
        (el) => (el.dataset.unban || el.dataset.priorityCompany || "").toLowerCase(),
      ),
    );
    $("company-suggestions").innerHTML = names
      .filter((name) => !taken.has(name.toLowerCase()))
      .map((name) => `<option value="${esc(name)}"></option>`)
      .join("");
  } catch {
    // Suggestions are a convenience: typing a name still works without them.
  }
}
for (const id of ["priority-name", "ban-name"]) {
  $(id).addEventListener("focus", (event) => suggestCompanies(event.target));
  $(id).addEventListener("input", (event) => {
    clearTimeout(suggestTimer);
    suggestTimer = setTimeout(() => suggestCompanies(event.target), 150);
  });
}

// AI assistant (MCP) page: how to connect, your usage, and everyone's for admins.
let mcpUrl = "";
async function loadMcp() {
  try {
    const data = await api("mcp");
    mcpUrl = data.url;
    $("mcp-url").value = data.url;
    $("mcp-disabled").classList.toggle("hidden", data.enabled);
    const me = data.me;
    $("mcp-me-title").textContent = me ? `Connected · last used ${age(me.last_used)}` : "Not used yet";
    $("mcp-me-detail").textContent = me
      ? `${me.calls_today} requests today · ${me.calls_7d} in 7 days · ${me.calls_total} in total since ${date(me.first_used)}.`
      : "Once Claude reads your radar, its usage shows here.";
    $("mcp-admin").classList.toggle("hidden", !data.users);
    if (!data.users) return;
    const t = data.totals;
    $("mcp-kpis").innerHTML = [
      [t.users, "Accounts that used MCP"],
      [t.active_7d, "Active in 7 days"],
      [t.calls_7d, "Requests in 7 days"],
    ]
      .map(([n, label]) => `<article class="kpi"><strong>${n}</strong><span>${label}</span></article>`)
      .join("");
    const peak = Math.max(1, ...data.daily.map((d) => d.calls));
    $("mcp-bars").innerHTML = data.daily
      .map(
        (d) =>
          `<span class="activity-bar" style="height:${Math.max(d.calls ? 8 : 2, Math.round((d.calls / peak) * 100))}%" title="${esc(d.day)}: ${d.calls} requests"></span>`,
      )
      .join("");
    $("mcp-rows").innerHTML = data.users.length
      ? data.users
          .map((u) => {
            const top = Object.entries(u.endpoints_30d)
              .slice(0, 2)
              .map(([name, calls]) => `${name} (${calls})`)
              .join(", ");
            return `<tr><th scope="row"><span translate="no">${esc(u.username)}</span></th><td>${esc(age(u.last_used))}</td><td>${esc(date(u.first_used))}</td><td>${u.calls_today}</td><td>${u.calls_7d}</td><td>${u.calls_30d}</td><td>${u.active_days_30d}</td><td>${esc(top || "—")}</td></tr>`;
          })
          .join("")
      : '<tr><td colspan="8" class="muted">Nobody has connected Claude yet.</td></tr>';
  } catch (error) {
    toast(error.message, true);
  }
}
$("mcp-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("mcp-url").value);
    toast("Connector URL copied.");
  } catch {
    $("mcp-url").select();
  }
});

// Getting started guide: Telegram, first search, optional Claude. Skippable.
const GUIDE_STEPS = [
  ["GETTING STARTED", "Welcome to Job Watcher"],
  ["STEP 1 OF 3 · ALERTS", "Get offers on Telegram"],
  ["STEP 2 OF 3 · YOUR RADAR", "Create your first search"],
  ["STEP 3 OF 3 · OPTIONAL", "Ask Claude about your offers"],
  ["ALL DONE", "Your radar is running"],
];
let guideStep = 0,
  guideResume = null,
  guideAutoChecked = false;
const guideKey = () => `jw-guide-${state.user?.id || "anon"}`;
function renderGuide() {
  document.querySelectorAll(".guide-step").forEach((el) => {
    el.hidden = Number(el.dataset.step) !== guideStep;
  });
  document.querySelectorAll(".guide-dots li").forEach((dot, index) => {
    dot.classList.toggle("active", index === guideStep);
    dot.classList.toggle("done", index < guideStep);
  });
  $("guide-step-label").textContent = GUIDE_STEPS[guideStep][0];
  $("guide-title").textContent = GUIDE_STEPS[guideStep][1];
  $("guide-back").hidden = guideStep === 0;
  $("guide-skip").hidden = guideStep === GUIDE_STEPS.length - 1;
  $("guide-next").textContent =
    guideStep === 0 ? "Let’s start" : guideStep === GUIDE_STEPS.length - 1 ? "Go to my radar" : "Next";
  const s = state.status;
  $("guide-telegram-done").classList.toggle("hidden", !s?.telegram_configured);
  $("guide-search-done").classList.toggle("hidden", !s?.searches.length);
  $("guide-mcp-url").textContent = mcpUrl || `${location.origin}/mcp`;
  if (guideStep === GUIDE_STEPS.length - 1) {
    const item = (ok, text, todo) =>
      `<li class="${ok ? "done" : ""}">${ok ? "✓" : "○"} ${ok ? text : todo}</li>`;
    $("guide-summary").innerHTML = [
      item(s?.telegram_configured, "Telegram alerts are connected.", "Telegram is not connected yet: open Telegram delivery when you’re ready."),
      item(s?.searches.length, `${s?.searches.length} saved ${s?.searches.length === 1 ? "search" : "searches"} on watch.`, "No search yet: create one from Saved searches."),
    ].join("");
  }
}
function openGuide(step = 0) {
  guideStep = step;
  guideResume = null;
  renderGuide();
  if (!$("guide-dialog").open) $("guide-dialog").showModal();
}
function finishGuide(outcome) {
  localStorage.setItem(guideKey(), outcome);
  $("guide-dialog").close();
}
function maybeAutoGuide() {
  if (guideAutoChecked || !state.user) return;
  guideAutoChecked = true;
  const s = state.status;
  if (localStorage.getItem(guideKey())) return;
  if (s.searches.length && s.telegram_configured) return;
  if (document.querySelector("dialog[open]")) return;
  openGuide(0);
}
$("guide-dialog").addEventListener("click", (event) => {
  const action = event.target.closest("[data-guide]")?.dataset.guide;
  if (action === "skip") finishGuide("skipped");
  if (action === "back") {
    guideStep = Math.max(0, guideStep - 1);
    renderGuide();
  }
  if (action === "next") {
    if (guideStep === GUIDE_STEPS.length - 1) return finishGuide("done");
    guideStep += 1;
    renderGuide();
  }
});
$("guide-dialog").addEventListener("cancel", () => localStorage.setItem(guideKey(), "skipped"));
$("guide-detect").addEventListener("click", async () => {
  $("guide-detect").disabled = true;
  $("guide-chat-status").textContent = "Looking…";
  try {
    const result = await api("telegram/detect-chat", {
      method: "POST",
      body: JSON.stringify({ bot_token: $("guide-token").value.trim() }),
    });
    if (result.bot)
      $("guide-bot-link").innerHTML = ` (<a href="https://t.me/${encodeURIComponent(result.bot)}" target="_blank" rel="noopener noreferrer">@${esc(result.bot)}</a>)`;
    const chat = result.chats[result.chats.length - 1];
    if (chat) {
      $("guide-chat-id").value = chat.id;
      $("guide-chat-status").textContent = `Found: ${chat.name || chat.id}`;
    } else {
      $("guide-chat-status").textContent = `No message yet. Open @${result.bot || "your bot"}, press Start, then try again.`;
    }
  } catch (error) {
    $("guide-chat-status").textContent = error.message;
  } finally {
    $("guide-detect").disabled = false;
  }
});
$("guide-telegram-form").addEventListener("submit", (event) => event.preventDefault());
$("guide-telegram-save").addEventListener("click", async () => {
  const button = $("guide-telegram-save");
  button.disabled = true;
  $("guide-telegram-result").textContent = "";
  try {
    if (!$("guide-chat-id").value.trim()) throw new Error("Select “Find my chat” first, or type your chat ID.");
    await api("telegram/settings", {
      method: "PUT",
      body: JSON.stringify({ bot_token: $("guide-token").value.trim(), chat_id: $("guide-chat-id").value.trim() }),
    });
    $("guide-token").value = "";
    await api("telegram/test", { method: "POST" });
    $("guide-telegram-result").textContent = "✓ Saved. A test message is on its way to Telegram.";
    await refresh();
    renderGuide();
  } catch (error) {
    $("guide-telegram-result").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
$("guide-new-search").addEventListener("click", () => {
  guideResume = 3;
  $("guide-dialog").close();
  searchDialog();
});
$("search-dialog").addEventListener("close", () => {
  if (guideResume == null) return;
  guideResume = null;
  // Let the save and its refresh land, then continue where the guide left off.
  setTimeout(() => openGuide(state.status?.searches.length ? 3 : 2), 700);
});
$("guide-open-mcp").addEventListener("click", () => {
  finishGuide("done");
  page("mcp");
  loadMcp();
});
