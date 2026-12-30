// Live graphs of the Monitoring and User activity pages (administrators only).
// Bars are plain HTML so that they resize by themselves. Every graph can be read by
// mouse, touch and keyboard (arrow keys move, Enter selects) and has a table below it.
const Charts = (() => {
  const LIVE_SECONDS = 15;
  const BOARDS_SHOWN = 8;
  // British English: 24-hour clock and day before month, like the rest of the site.
  const locale = () => (document.documentElement.lang === "fr" ? "fr" : "en-GB");
  const number = (value) => value.toLocaleString(locale());
  const sum = (values) => values.reduce((total, value) => total + value, 0);
  const milliseconds = (value) =>
    value < 1000 ? `${Math.round(value)} ms` : `${number(Math.round(value / 100) / 10)} s`;
  const time = (seconds, options) =>
    new Date(seconds * 1000).toLocaleString(locale(), options);
  const CLOCK = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  const DAY = { weekday: "short", day: "numeric" };
  const translated = (text) => (language === "fr" && fr(text)) || text;

  // ---------- Tooltip, shared by every graph ----------
  const tip = document.createElement("div");
  tip.className = "viz-tip";
  tip.hidden = true;
  tip.setAttribute("aria-hidden", "true");
  document.body.append(tip);
  function showTip(area, share, title, rows) {
    tip.innerHTML = `<p>${esc(title)}</p><ul>${rows
      .map(([value, label, tone]) =>
        `<li>${tone ? `<i class="${tone}"></i>` : ""}<strong>${esc(value)}</strong> <span>${esc(label)}</span></li>`)
      .join("")}</ul>`;
    tip.hidden = false;
    const box = area.getBoundingClientRect();
    const x = box.left + box.width * share - tip.offsetWidth / 2;
    const above = box.top - tip.offsetHeight - 10;
    tip.style.left = `${Math.max(8, Math.min(innerWidth - tip.offsetWidth - 8, x))}px`;
    tip.style.top = `${above > 8 ? above : box.bottom + 10}px`;
  }
  const hideTip = () => (tip.hidden = true);
  addEventListener("scroll", hideTip, { passive: true, capture: true });

  // ---------- Reading a graph: the same gestures and keys everywhere ----------
  // `at` finds the position under the pointer, `read` says what is there.
  function readable(area, { count, at, read, share, move, select, rowLength }) {
    let index = null;
    let touch = false;
    area.tabIndex = 0;
    area.setAttribute("role", "slider");
    area.setAttribute("aria-valuemin", "0");
    const describe = (i) => {
      const { title, rows } = read(i);
      area.setAttribute("aria-valuemax", String(count() - 1));
      area.setAttribute("aria-valuenow", String(i));
      area.setAttribute(
        "aria-valuetext",
        `${title}: ${rows.map(([value, label]) => `${value} ${translated(label)}`).join(", ")}`,
      );
      return { title, rows };
    };
    function go(i) {
      if (!count()) return;
      index = Math.max(0, Math.min(count() - 1, i));
      const { title, rows } = describe(index);
      move(index);
      showTip(area, share(index), title, rows);
    }
    function leave() {
      move(null);
      hideTip();
    }
    area.addEventListener("pointermove", (event) => {
      if (event.pointerType === "mouse") go(at(event));
    });
    area.addEventListener("pointerdown", (event) => (touch = event.pointerType !== "mouse"));
    area.addEventListener("pointerleave", (event) => {
      if (event.pointerType === "mouse") leave();
    });
    area.addEventListener("click", (event) => {
      if (!count()) return;
      if (touch) go(at(event));
      select?.(at(event));
    });
    area.addEventListener("focus", () => {
      if (area.matches(":focus-visible")) go(index ?? count() - 1);
    });
    area.addEventListener("blur", leave);
    area.addEventListener("keydown", (event) => {
      const now = index ?? count() - 1;
      const row = rowLength || 1;
      const target = {
        ArrowLeft: now - 1, ArrowRight: now + 1, ArrowUp: now - row, ArrowDown: now + row,
        Home: 0, End: count() - 1,
      }[event.key];
      if (target !== undefined) {
        event.preventDefault();
        // Up and down must not slide along the row at the edges of a grid.
        if (row === 1 || (target >= 0 && target < count())) go(target);
      } else if ((event.key === "Enter" || event.key === " ") && select) {
        event.preventDefault();
        select(now);
      } else if (event.key === "Escape") leave();
    });
    if (count()) describe(count() - 1);
  }
  const columnAt = (area, count) => (event) => {
    const box = area.getBoundingClientRect();
    return Math.max(0, Math.min(count - 1, Math.floor(((event.clientX - box.left) / box.width) * count)));
  };

  // Graphs of one group share their time axis: pointing at one marks them all.
  function group() {
    const cursors = new Map();
    return {
      cursors,
      move: (i) => cursors.forEach((mark) => mark(i)),
    };
  }
  function cursor(area, count) {
    const line = document.createElement("span");
    line.className = "viz-cursor";
    line.hidden = true;
    area.append(line);
    return (i) => {
      line.hidden = i === null;
      if (i !== null) line.style.left = `${((i + 0.5) / count) * 100}%`;
    };
  }

  // A round top for the scale whose half is round too.
  function ceiling(value) {
    const power = 10 ** Math.floor(Math.log10(Math.max(value, 1)));
    const top = [1, 2, 4, 6, 8, 10].find((step) => step * power >= value) * power;
    return Math.max(2, top);
  }
  const ticksHtml = (ticks, count) =>
    ticks
      .map(([i, label]) => `<span style="left:${((i + 0.5) / count) * 100}%">${esc(label)}</span>`)
      .join("");

  // ---------- Column or line graph ----------
  // spec: title, figure, unit, delta, series [{name, tone, values}], line, ticks, format,
  // read(i), group, select, selected, open (the last column is still filling up)
  function plot(host, spec) {
    const count = spec.series[0].values.length;
    const totals = Array.from({ length: count }, (_, i) => sum(spec.series.map((s) => s.values[i] || 0)));
    const top = ceiling(Math.max(0, ...totals));
    const format = spec.format || number;
    let view = host.viz;
    if (!view || view.count !== count || !host.contains(view.area)) {
      host.innerHTML = `<div class="viz-head"><h2 id="${host.id}-title"></h2></div>
        <p class="viz-figure"><strong></strong> <span class="viz-unit"></span></p>
        <p class="viz-delta"></p>
        <div class="viz-plot"><div class="viz-scale" aria-hidden="true"><span></span><span></span><span>0</span></div>
        <div class="viz-area" aria-labelledby="${host.id}-title">${
          spec.line
            ? '<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path /></svg>'
            : Array.from({ length: count }, () =>
                `<div class="viz-col">${spec.series.map((s) => `<i class="${s.tone}"></i>`).join("")}</div>`).join("")
        }</div><div class="viz-ticks" aria-hidden="true"></div></div>${
          spec.series.length > 1
            ? `<ul class="viz-legend">${spec.series.map((s) => `<li><i class="${s.tone}"></i> <span>${esc(s.name)}</span></li>`).join("")}</ul>`
            : ""
        }`;
      const area = host.querySelector(".viz-area");
      view = host.viz = { count, area, columns: [...area.querySelectorAll(".viz-col")], spec };
      spec.group.cursors.set(host, cursor(area, count));
      readable(area, {
        count: () => view.count,
        at: columnAt(area, count),
        share: (i) => (i + 0.5) / count,
        read: (i) => view.spec.read(i),
        move: spec.group.move,
        select: spec.select && ((i) => view.spec.select(i)),
      });
      area.offsetHeight; // The columns start flat, then grow.
    }
    view.spec = spec;
    const put = (selector, text) => {
      const node = host.querySelector(selector);
      if (node.textContent !== text) node.textContent = text;
    };
    put("h2", spec.title);
    put(".viz-figure strong", spec.figure);
    put(".viz-unit", spec.unit || "");
    const delta = host.querySelector(".viz-delta");
    delta.className = `viz-delta ${spec.delta?.tone || ""}`;
    delta.innerHTML = spec.delta
      ? `${spec.delta.value ? `<b>${esc(spec.delta.value)}</b> ` : ""}<span>${esc(spec.delta.label)}</span>`
      : "";
    const [high, middle] = host.querySelectorAll(".viz-scale span");
    high.textContent = format(top);
    middle.textContent = format(top / 2);
    host.querySelector(".viz-ticks").innerHTML = ticksHtml(spec.ticks, count);
    if (spec.line) {
      const points = totals
        .map((value, i) => [((i + 0.5) / count) * 100, 100 - (value / top) * 100, value])
        .filter(([, , value]) => value);
      view.area.querySelector("path").setAttribute(
        "d", points.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(2)} ${y.toFixed(2)}`).join(""),
      );
      view.area.querySelectorAll(".viz-point").forEach((point) => point.remove());
      // A few lone measures would be invisible as a line.
      if (points.length <= 16)
        view.area.insertAdjacentHTML("beforeend", points
          .map(([x, y]) => `<span class="viz-point" style="left:${x}%;top:${y}%"></span>`).join(""));
    } else {
      view.columns.forEach((column, i) => {
        column.classList.toggle("open", Boolean(spec.open) && i === count - 1);
        column.classList.toggle("selected", spec.selected === i);
        [...column.children].forEach((bar, s) => {
          const value = spec.series[s].values[i] || 0;
          bar.style.height = value ? `max(2px, ${(value / top) * 100}%)` : "0";
        });
      });
    }
    view.area.classList.toggle("selectable", Boolean(spec.select));
  }

  function compare(current, before, upIsGood, format = number) {
    if (before == null || current == null) return { label: "Nothing to compare with yet" };
    const change = current - before;
    if (format(Math.abs(change)) === format(0)) return { label: "Same as the period before" };
    return {
      value: `${change > 0 ? "▲" : "▼"} ${format(Math.abs(change))}`,
      label: change > 0 ? "more than the period before" : "less than the period before",
      tone: change > 0 === upIsGood ? "good" : "bad",
    };
  }

  // ---------- Live refresh: only for the page on screen ----------
  function live(name, load) {
    let updated = 0, paused = false, loading = false, again = false;
    const label = $(`${name}-updated`), button = $(`${name}-pause`);
    const visible = () => !document.hidden && $(`page-${name}`).classList.contains("active");
    const say = (text) => label.textContent !== text && (label.textContent = text);
    function tell() {
      if (paused) say("Paused");
      else if (updated) say(`Live, updated ${Math.round(Date.now() / 1000 - updated)}s ago`);
    }
    async function run() {
      if (loading) return void (again = true);
      loading = true;
      try {
        await load();
        updated = Date.now() / 1000;
        label.parentElement.classList.remove("failed");
        tell();
      } catch (error) {
        label.parentElement.classList.add("failed");
        say(error.message);
      } finally {
        loading = false;
        if (again) {
          again = false;
          void run();
        }
      }
    }
    button.addEventListener("click", () => {
      paused = !paused;
      button.textContent = paused ? "Resume" : "Pause";
      button.setAttribute("aria-pressed", String(paused));
      label.parentElement.classList.toggle("paused", paused);
      tell();
      if (!paused) run();
    });
    setInterval(() => {
      if (paused || !state.token || !visible()) return;
      if (Date.now() / 1000 - updated >= LIVE_SECONDS) run();
      else if (!label.parentElement.classList.contains("failed")) tell();
    }, 5000);
    return run;
  }
  function periods(id, change) {
    $(id).addEventListener("click", (event) => {
      const button = event.target.closest("[data-period]");
      if (!button) return;
      $(id).querySelectorAll("button").forEach((item) =>
        item.setAttribute("aria-pressed", String(item === button)));
      change(Number(button.dataset.period));
    });
  }

  // ==================== Monitoring ====================
  const outcomes = {
    ok: ["Worked", ""],
    rate_limited: ["Too many requests", "warning"],
    blocked: ["Blocked", "warning"],
    error: ["Error", "warning"],
  };
  const TICK_SECONDS = { 1: 900, 6: 7200, 24: 6 * 3600, 96: 86400, 168: 2 * 86400 };
  const checksGroup = group();
  let hours = 24, timeline = null, board = null, slice = null, order = [], allBoards = false;
  let log = null;

  const checksIn = (source, i) => source.ok[i] + source.rate_limited[i] + source.blocked[i] + source.error[i];
  function sliceTitle(i) {
    const from = timeline.since + i * timeline.size;
    const to = from + timeline.size;
    const day = time(from, DAY);
    return `${day}, ${time(from, CLOCK)} – ${time(to, CLOCK)}`;
  }
  function timeTicks() {
    const { since, size, count } = timeline;
    const step = TICK_SECONDS[hours];
    const ticks = [];
    for (let i = 0; i < count; i++) {
      const at = since + i * size;
      // The first slice of each step on the reader's own clock, midnight included.
      const place = (moment) => Math.floor((moment - new Date(moment * 1000).getTimezoneOffset() * 60) / step);
      if (place(at) !== place(at - size) && i > count * 0.03 && i < count * 0.96)
        ticks.push([i - 0.5, time(at, step >= 86400 ? DAY : CLOCK)]);
    }
    return ticks;
  }
  // A quiet slice keeps the last result for up to an hour: some boards are only
  // checked every half hour, and waiting for the next round is not a failure.
  function slots(source) {
    let last = null, lastIndex = 0;
    return source.ok.map((ok, i) => {
      const total = checksIn(source, i);
      if (total) {
        last = ok >= total * 0.9 ? "ok" : ok ? "partial" : "down";
        lastIndex = i;
        return last;
      }
      return last && (i - lastIndex) * timeline.size <= 3600 ? `${last} kept` : "none";
    });
  }
  function boardRows(source, i) {
    const total = checksIn(source, i);
    if (!total) return [["0", "checks in this moment"]];
    return [
      [`${number(source.ok[i])}/${number(total)}`, "checks worked", "slot ok"],
      ...["rate_limited", "blocked", "error"]
        .filter((kind) => source[kind][i])
        .map((kind) => [number(source[kind][i]), REFUSALS[kind][0], REFUSALS[kind][1]]),
      [number(source.new[i]), "new offers", "tone-1"],
    ];
  }
  const REFUSALS = {
    rate_limited: ["Too many requests", "tone-2"],
    blocked: ["Blocked", "tone-3"],
    error: ["Errors", "tone-4"],
  };

  function sortBoards() {
    const trouble = (source) => sum(slots(source).map((slot) => (slot === "down" ? 2 : slot === "partial" ? 1 : 0)));
    const known = new Set(order);
    const fresh = timeline.sources
      .filter((source) => !known.has(source.source))
      .sort((a, b) =>
        BIG_THREE.includes(b.source) - BIG_THREE.includes(a.source) ||
        trouble(b) - trouble(a) || sourceName(a.source).localeCompare(sourceName(b.source)))
      .map((source) => source.source);
    // Boards keep their place while the page refreshes by itself.
    order = [...order, ...fresh];
  }
  function lastCheck(source) {
    if (!source.last) return ["No recent check", ""];
    const [label, tone] = outcomes[source.last.outcome] || outcomes.error;
    return [label, tone, age(source.last.at)];
  }
  function drawBoards() {
    const host = $("boards");
    const bySource = new Map(timeline.sources.map((source) => [source.source, source]));
    const present = order.filter((key) => bySource.has(key));
    const shown = allBoards ? present : present.slice(0, BOARDS_SHOWN);
    if (board && !shown.includes(board) && bySource.has(board)) shown.push(board);
    if (!shown.length) {
      host.innerHTML = '<p class="muted">No checks in this period. They appear as soon as the scanner runs.</p>';
      $("boards-more").hidden = true;
      return;
    }
    const layout = `${timeline.count}|${shown.join()}`;
    if (host.dataset.layout !== layout) {
      const focused = document.activeElement?.closest?.("#boards [data-board]")?.dataset.board;
      const onCells = document.activeElement?.classList.contains("board-slots");
      host.dataset.layout = layout;
      host.innerHTML = shown
        .map((key) => `<div class="board" data-board="${esc(key)}"><button type="button" class="board-name">${logo(key)}<span class="board-text"><span translate="no">${esc(sourceName(key))}</span><small></small></span></button><div class="board-slots" style="--slots:${timeline.count}">${'<i class="slot"></i>'.repeat(timeline.count)}</div><span class="board-rate"></span></div>`)
        .join("") + '<div class="board board-axis" aria-hidden="true"><span></span><div class="viz-ticks"></div><span></span></div>';
      for (const key of checksGroup.cursors.keys())
        if (typeof key === "string") checksGroup.cursors.delete(key);
      host.querySelectorAll("[data-board]").forEach((row) => {
        const key = row.dataset.board;
        const area = row.querySelector(".board-slots");
        const { count } = timeline;
        const find = () => timeline.sources.find((source) => source.source === key);
        area.setAttribute("aria-label", sourceName(key));
        checksGroup.cursors.set(key, cursor(area, count));
        readable(area, {
          count: () => (find() ? count : 0),
          at: columnAt(area, count),
          share: (i) => (i + 0.5) / count,
          read: (i) => ({ title: `${sourceName(key)}, ${sliceTitle(i)}`, rows: boardRows(find(), i) }),
          move: checksGroup.move,
          select: (i) => selectSlice(i, key),
        });
        row.querySelector(".board-name").addEventListener("click", () => selectBoard(board === key ? null : key));
      });
      if (focused) {
        const row = host.querySelector(`[data-board="${CSS.escape(focused)}"]`);
        row?.querySelector(onCells ? ".board-slots" : ".board-name").focus({ preventScroll: true });
      }
    }
    host.querySelector(".viz-ticks").innerHTML = ticksHtml(timeTicks(), timeline.count);
    host.querySelectorAll("[data-board]").forEach((row) => {
      const source = bySource.get(row.dataset.board);
      const cells = row.querySelectorAll(".slot");
      slots(source).forEach((slot, i) => (cells[i].className = `slot ${slot}`));
      const [label, tone, when] = lastCheck(source);
      row.querySelector("small").innerHTML =
        `<span class="${tone ? "bad" : ""}">${esc(label)}</span>${when ? ` · <span>${esc(when)}</span>` : ""}`;
      const total = sum(source.ok.map((_, i) => checksIn(source, i)));
      row.querySelector(".board-rate").innerHTML = `<b>${pct(total ? sum(source.ok) / total : null)}</b> <small>worked</small>`;
      row.classList.toggle("selected", board === row.dataset.board);
      row.querySelector(".board-name").setAttribute("aria-pressed", String(board === row.dataset.board));
    });
    const more = $("boards-more");
    more.hidden = present.length <= BOARDS_SHOWN;
    more.textContent = allBoards ? "Show fewer boards" : `Show all ${present.length} boards`;
  }

  function drawChecks() {
    const { count, sources, previous } = timeline;
    const chosen = board ? sources.filter((source) => source.source === board) : sources;
    const column = (key) => Array.from({ length: count }, (_, i) => sum(chosen.map((source) => source[key][i])));
    const fresh = column("new"), timed = column("timed"), spent = column("duration_ms");
    const kinds = Object.fromEntries(["ok", "rate_limited", "blocked", "error"].map((kind) => [kind, column(kind)]));
    const refusedAt = (i) => kinds.rate_limited[i] + kinds.blocked[i] + kinds.error[i];
    const average = spent.map((value, i) => (timed[i] ? value / timed[i] : 0));
    const checks = sum(Object.values(kinds).map(sum));
    const refused = checks - sum(kinds.ok);
    const mean = sum(timed) ? sum(spent) / sum(timed) : null;
    const before = board ? [previous[board]].filter(Boolean) : Object.values(previous);
    const past = (key) => (before.length ? sum(before.map((item) => item[key])) : null);
    const pastTimed = past("timed");
    const ticks = timeTicks();
    const selected = slice ? Math.round((slice.since - timeline.since) / timeline.size) : null;
    const read = (i) => ({
      title: sliceTitle(i),
      rows: [
        [number(fresh[i]), "new offers", "tone-1"],
        ...Object.entries(REFUSALS).filter(([kind]) => kinds[kind][i]).map(([kind, [name, tone]]) => [number(kinds[kind][i]), name, tone]),
        [`${number(kinds.ok[i])}/${number(kinds.ok[i] + refusedAt(i))}`, "checks worked"],
        [average[i] ? milliseconds(average[i]) : "—", "average answer time"],
      ],
    });
    const shared = { ticks, read, group: checksGroup, selected, open: true, select: (i) => selectSlice(i) };
    plot($("chart-new"), {
      ...shared,
      title: "New offers found",
      figure: number(sum(fresh)),
      delta: compare(sum(fresh), past("new"), true),
      series: [{ name: "New offers", tone: "tone-1", values: fresh }],
    });
    plot($("chart-refused"), {
      ...shared,
      title: "Checks refused or failed",
      figure: number(refused),
      unit: `of ${number(checks)} checks`,
      delta: compare(refused, past("refused"), false),
      series: Object.entries(REFUSALS).map(([kind, [name, tone]]) => ({ name, tone, values: kinds[kind] })),
    });
    plot($("chart-duration"), {
      ...shared,
      title: "Average answer time",
      figure: mean == null ? "—" : milliseconds(mean),
      delta: compare(mean, pastTimed ? past("duration_ms") / pastTimed : null, false, milliseconds),
      format: milliseconds,
      line: true,
      series: [{ name: "Average answer time", tone: "tone-1", values: average }],
    });
    const scope = $("monitoring-scope");
    scope.hidden = !board;
    if (board)
      scope.innerHTML = `<span>Graphs and checks of</span> <b translate="no">${esc(sourceName(board))}</b> <button type="button" class="secondary">Show all boards</button>`;
    drawTable($("monitoring-table"), () => ({
      head: ["When", "Checks", "Worked", "Too many requests", "Blocked", "Errors", "New offers", "Average answer time"],
      rows: Array.from({ length: count }, (_, i) => [
        sliceTitle(i), kinds.ok[i] + refusedAt(i), kinds.ok[i], kinds.rate_limited[i], kinds.blocked[i], kinds.error[i],
        fresh[i], average[i] ? milliseconds(average[i]) : "—",
      ]).reverse(),
    }));
  }

  function drawLog() {
    $("log-live").hidden = !slice;
    const title = slice ? "Checks behind this moment" : "Latest checks";
    if ($("log-title").textContent !== title) $("log-title").textContent = title;
    const { checks, total } = log;
    const scope = slice ? slice.title : "";
    $("log-note").innerHTML = [
      scope && `<span>${esc(scope)}</span>`,
      board && `<span translate="no">${esc(sourceName(board))}</span>`,
      slice && total > checks.length && `<span>${checks.length} of ${number(total)} shown</span>`,
    ].filter(Boolean).join(" · ");
    $("checks-log").innerHTML = checks.length
      ? checks.map((check) => {
          const [label, tone] = outcomes[check.outcome] || outcomes.error;
          const detail = check.outcome === "ok"
            ? `<span>${number(check.fetched || 0)} offers read</span>${check.new ? ` · <b>${check.new} new</b>` : ""}`
            : `${check.status_code ? `HTTP ${check.status_code}` : ""}${check.status_code && check.error ? " · " : ""}<span translate="no">${esc(check.error || "")}</span>`;
          return `<li><time>${esc(time(check.at, { ...CLOCK, second: "2-digit" }))}</time><b translate="no">${esc(sourceName(check.source))}</b><span class="badge ${tone}">${label}</span><span class="viz-detail">${detail}</span><span class="viz-took">${check.duration_ms == null ? "" : milliseconds(check.duration_ms)}</span></li>`;
        }).join("")
      : '<li class="viz-none">No check in this moment. Boards are visited in turns.</li>';
  }

  let request = 0, ready = false;
  async function loadChecks() {
    const mine = ++request;
    const prepared = ready ? "&ready=1" : "";
    ready = false;
    const params = new URLSearchParams({ limit: slice ? "100" : "12" });
    if (board) params.set("source", board);
    if (slice) {
      params.set("since", slice.since);
      params.set("until", slice.until);
    }
    const asked = hours;
    const [nextTimeline, nextLog] = await Promise.all([
      api(`admin/checks-timeline?hours=${asked}${prepared}`),
      api(`admin/checks-log?${params}`),
    ]);
    if (mine !== request) return;
    timeline = nextTimeline;
    log = nextLog;
    // The selected moment has left the window.
    if (slice && slice.since < timeline.since) {
      slice = null;
      return loadChecks();
    }
    drawMonitoring();
  }
  function drawMonitoring() {
    if (!timeline) return;
    sortBoards();
    drawBoards();
    drawChecks();
    drawLog();
    $("monitoring-viz").classList.remove("waiting");
  }
  const runMonitoring = live("monitoring", loadChecks);
  // Opening the page shows the server's prepared copy at once, then the current one.
  async function openMonitoring(prepared) {
    ready = Boolean(prepared);
    await runMonitoring();
    if (prepared) await runMonitoring();
  }
  function reloadMonitoring() {
    request++;
    $("monitoring-viz").classList.add("waiting");
    return runMonitoring();
  }
  function selectBoard(key) {
    board = key;
    drawBoards();
    drawChecks();
    reloadMonitoring();
  }
  function selectSlice(i, key) {
    const since = timeline.since + i * timeline.size;
    const same = slice?.since === since && (key === undefined || key === board);
    slice = same ? null : { since, until: since + timeline.size, title: sliceTitle(i) };
    if (key !== undefined && !same) board = key;
    drawBoards();
    drawChecks();
    reloadMonitoring();
  }
  periods("monitoring-period", (value) => {
    hours = checksHours = value;
    slice = null;
    order = [];
    reloadMonitoring();
    refreshChecks();
  });
  $("boards-more").addEventListener("click", () => {
    allBoards = !allBoards;
    drawBoards();
  });
  $("monitoring-scope").addEventListener("click", (event) => {
    if (event.target.closest("button")) selectBoard(null);
  });
  $("log-live").addEventListener("click", () => {
    slice = null;
    drawChecks();
    reloadMonitoring();
    $("log-title").scrollIntoView({ block: "nearest" });
  });

  // ==================== Tables behind the graphs ====================
  function drawTable(details, build) {
    details.build = build;
    if (details.open) fillTable(details);
  }
  function fillTable(details) {
    if (!details.build) return;
    const { head, rows } = details.build();
    details.querySelector("table").innerHTML = `<thead><tr>${head.map((name) => `<th scope="col">${esc(name)}</th>`).join("")}</tr></thead><tbody>${rows
      .map(([name, ...cells]) => `<tr><th scope="row">${esc(name)}</th>${cells.map((cell) => `<td>${esc(typeof cell === "number" ? number(cell) : cell)}</td>`).join("")}</tr>`)
      .join("")}</tbody>`;
  }
  document.querySelectorAll(".viz-table").forEach((details) =>
    details.addEventListener("toggle", () => details.open && fillTable(details)));

  // ==================== User activity ====================
  const usersGroup = group();
  let days = 30, report = null, usersRequest = 0;
  const dayDate = (day) => new Date(`${day}T12:00:00`);
  const dayName = (day) => dayDate(day).toLocaleDateString(locale(), { weekday: "long", day: "numeric", month: "long" });
  const shortDay = (day) => dayDate(day).toLocaleDateString(locale(), { day: "numeric", month: "short" });
  function dayTicks(list) {
    const step = list.length <= 7 ? 2 : list.length <= 30 ? 7 : 21;
    const ticks = [];
    for (let i = list.length - 1 - Math.floor(step / 2); i >= 0; i -= step) ticks.unshift([i, shortDay(list[i].day)]);
    return ticks;
  }
  const weekday = (index, width = "long") =>
    // 1 January 2024 was a Monday.
    new Date(2024, 0, 1 + index).toLocaleDateString(locale(), { weekday: width });

  function drawDays() {
    const list = report.days;
    const read = (i) => ({
      title: dayName(list[i].day),
      rows: [
        [number(list[i].active), "active accounts"],
        [number(list[i].minutes), "active minutes"],
        [number(list[i].logins), "sign-ins"],
        [number(list[i].opened), "offers opened"],
        [number(list[i].applied), "marked as applied"],
      ],
    });
    const shared = { ticks: dayTicks(list), read, group: usersGroup, open: true };
    const values = (key) => list.map((day) => day[key]);
    const one = (key) => [{ name: key, tone: "tone-1", values: values(key) }];
    const peak = Math.max(...values("active"));
    plot($("chart-active"), {
      ...shared, title: "Active accounts per day", figure: number(peak), unit: "on the busiest day", series: one("active"),
    });
    plot($("chart-minutes"), {
      ...shared, title: "Active minutes", figure: number(sum(values("minutes"))), unit: "in total", series: one("minutes"),
    });
    plot($("chart-opened"), {
      ...shared, title: "Offers opened", figure: number(sum(values("opened"))), unit: "in total", series: one("opened"),
    });
    drawTable($("activity-table"), () => ({
      head: ["Day", "Active accounts", "Active minutes", "Sign-ins", "Offers opened", "Marked as applied"],
      rows: list.map((day) => [dayName(day.day), day.active, day.minutes, day.logins, day.opened, day.applied]).reverse(),
    }));
  }
  function drawWeek() {
    const host = $("chart-week");
    const flat = report.week.flat();
    const top = Math.max(...flat);
    const best = flat.indexOf(top);
    const hour = (h) => new Date(2024, 0, 1, h).toLocaleTimeString(locale(), CLOCK);
    const name = (i) => `${weekday(Math.floor(i / 24))}, ${hour(i % 24)} – ${hour((i % 24) + 1)}`;
    if (!host.querySelector(".viz-week")) {
      host.innerHTML = `<h2 id="week-title">Busiest hours</h2><p class="viz-note" id="week-best"></p>
        <div class="viz-week"><div class="week-days" aria-hidden="true"></div><div class="week-cells" aria-labelledby="week-title">${"<i></i>".repeat(168)}</div><div class="viz-ticks" aria-hidden="true"></div></div>
        <p class="week-legend" aria-hidden="true"><span>Fewer</span>${[0, 1, 2, 3, 4].map((level) => `<i data-level="${level}"></i>`).join("")}<span>More actions</span></p>`;
      const area = host.querySelector(".week-cells");
      const cells = area.children;
      let marked = null;
      readable(area, {
        count: () => 168,
        rowLength: 24,
        at: (event) => {
          const box = area.getBoundingClientRect();
          const x = Math.min(23, Math.max(0, Math.floor(((event.clientX - box.left) / box.width) * 24)));
          const y = Math.min(6, Math.max(0, Math.floor(((event.clientY - box.top) / box.height) * 7)));
          return y * 24 + x;
        },
        share: (i) => ((i % 24) + 0.5) / 24,
        read: (i) => {
          const count = report.week[Math.floor(i / 24)][i % 24];
          return {
            title: name(i),
            rows: [[number(count), "actions"]],
          };
        },
        move: (i) => {
          marked?.classList.remove("marked");
          marked = i === null ? null : cells[i];
          marked?.classList.add("marked");
        },
      });
    }
    host.querySelector(".week-days").innerHTML = [0, 1, 2, 3, 4, 5, 6].map((d) => `<span>${esc(weekday(d, "short"))}</span>`).join("");
    host.querySelector(".viz-ticks").innerHTML = ticksHtml([0, 6, 12, 18].map((h) => [h, hour(h)]), 24);
    $("week-best").innerHTML = top
      ? `<span>Most active:</span> <b>${esc(name(best))}</b> (<span>${number(top)} actions</span>)`
      : "No actions recorded in this period.";
    [...host.querySelector(".week-cells").children].forEach((cell, i) => {
      cell.dataset.level = flat[i] ? Math.max(1, Math.ceil((flat[i] / top) * 4)) : 0;
    });
  }
  function rows(host, title, note, items) {
    if (!host.querySelector("ul") || host.children.length !== 3)
      host.innerHTML = '<h2></h2><p class="viz-note"></p><ul class="viz-rows"></ul>';
    const list = host.querySelector("ul");
    host.querySelector("h2").textContent = title;
    host.querySelector("p").textContent = note;
    const top = Math.max(1, ...items.map((item) => item.count));
    const layout = items.map((item) => item.name).join("|");
    if (list.dataset.layout !== layout) {
      list.dataset.layout = layout;
      list.innerHTML = items.map((item) => `<li><span>${esc(item.name)}</span><b></b><div><i class="tone-1"></i></div></li>`).join("");
      list.offsetHeight;
    }
    items.forEach((item, i) => {
      list.children[i].querySelector("b").textContent = number(item.count) + (item.share == null ? "" : ` (${item.share} %)`);
      list.children[i].querySelector("i").style.width = `${(item.count / top) * 100}%`;
    });
  }
  function drawActivity() {
    if (!report) return;
    const online = report.online.map((user) => user.username);
    $("activity-online").innerHTML = online.length
      ? `<span>Online now:</span> <b translate="no">${esc(online.join(", "))}</b>`
      : "Nobody is online right now.";
    drawDays();
    drawWeek();
    rows($("chart-features"), "Most used features",
      report.features.length ? "Actions in this period, all accounts together." : "No actions recorded in this period.", report.features);
    const { sent, opened, applied } = report.funnel;
    const share = (count) => (sent ? Math.round((count / sent) * 100) : 0);
    rows($("chart-funnel"), "From alert to application", "What happened to the alerts sent in this period.", [
      { name: "Alerts sent", count: sent },
      { name: "Opened", count: opened, share: share(opened) },
      { name: "Applied", count: applied, share: share(applied) },
    ]);
    $("activity-feed").innerHTML = report.feed.length
      ? report.feed.map((event) => {
          const text = activityText(event);
          return `<li><time>${esc(age(event.created_at))}</time><b translate="no">${esc(event.username)}</b><span class="viz-detail"><span>${esc(activityLabels[event.kind] || event.kind)}</span>${text ? ` <span class="muted" translate="no">${esc(text)}</span>` : ""}</span></li>`;
        }).join("")
      : '<li class="viz-none">No activity recorded yet.</li>';
    $("activity-viz").classList.remove("waiting");
  }
  async function loadActivity() {
    const mine = ++usersRequest;
    const data = await api(`admin/activity-report?days=${days}`);
    if (mine !== usersRequest) return;
    report = data;
    drawActivity();
  }
  const runActivity = live("activity", loadActivity);
  periods("activity-period", (value) => {
    days = value;
    usersRequest++;
    $("activity-viz").classList.add("waiting");
    runActivity();
  });

  function accountDays(host, daily) {
    plot(host, {
      title: "Active minutes, last 30 days",
      figure: number(sum(daily.map((day) => day.minutes))),
      unit: "in total",
      ticks: dayTicks(daily),
      group: group(),
      open: true,
      series: [{ name: "Active minutes", tone: "tone-1", values: daily.map((day) => day.minutes) }],
      read: (i) => ({
        title: dayName(daily[i].day),
        rows: [
          [number(daily[i].minutes), "active minutes"],
          [number(daily[i].logins), "sign-ins"],
          [number(daily[i].opened), "offers opened"],
          [number(daily[i].applied), "marked as applied"],
        ],
      }),
    });
  }

  // ==================== French ====================
  Object.assign(FR, {
    "ADMINISTRATORS ONLY": "RÉSERVÉ AUX ADMINISTRATEURS",
    "Service monitoring": "Supervision du service",
    "No open incidents. Every monitored source is working.": "Aucun incident en cours. Tous les sites surveillés fonctionnent.",
    "How many checks worked, how many were refused (\"too many requests\" or blocked), and how long each board went without a successful scan. Select a board for its log.":
      "Combien de vérifications ont réussi ou ont été refusées (« trop de requêtes » ou blocage), et combien de temps chaque site est resté sans passage réussi. Choisissez un site pour son journal.",
    "Board": "Site",
    "Success": "Réussite",
    "Avg between scans": "Écart moyen",
    "Longest without scan": "Plus longue absence",
    "Down (gaps > 10 min)": "En panne (écarts > 10 min)",
    "Phone paging": "Alertes sur le téléphone",
    "Your phone rings through the free ntfy app when the scanner stops or JobTeaser or HelloWork go 10 minutes without a successful scan (LinkedIn: two missed 30-minute rounds). Each problem rings at most once an hour, until it recovers.":
      "Votre téléphone sonne via l’application gratuite ntfy si le scanner s’arrête, ou si JobTeaser ou HelloWork restent 10 minutes sans passage réussi (LinkedIn : deux passages de 30 minutes manqués). Chaque problème sonne au plus une fois par heure, jusqu’au retour à la normale.",
    "Send test page": "Envoyer un test",
    "Paging:": "Alertes :",
    "Subscribe in the ntfy app to:": "Abonnez-vous dans l’application ntfy à :",
    "Claude diagnosis:": "Diagnostic par Claude :",
    "Self-healing:": "Réparation automatique :",
    "Pushes today:": "Envois aujourd’hui :",
    "Events": "Événements",
    "Problem": "Problème",
    "Attention": "Attention",
    "Recovered": "Rétabli",
    "Who uses the radar and how: sign-ins, what they search for, which offers they open and apply to. Select an account for its timeline.":
      "Qui utilise le radar et comment : connexions, recherches, offres ouvertes et candidatures. Choisissez un compte pour voir son historique.",
    "Active today": "Actifs aujourd’hui",
    "Active in 7 days": "Actifs sur 7 jours",
    "Sign-ins in 7 days": "Connexions sur 7 jours",
    "Used automation": "Automatisation utilisée",
    "Account": "Compte",
    "Last seen": "Vu",
    "Sign-ins (30 d)": "Connexions (30 j)",
    "Active days (30 d)": "Jours actifs (30 j)",
    "Searches": "Recherches",
    "Alerts (30 d)": "Alertes (30 j)",
    "Alert → open": "Alerte → ouverture",
    "Automation": "Automatisation",
    "no Telegram": "sans Telegram",
    "Opened, applied and alert counts include history. Sign-ins, active days and the timeline start from when this page was added. Active time counts minutes with at least one request. Automation shows when an account’s key was last used and how many statuses it changed.":
      "Les ouvertures, candidatures et alertes incluent l’historique. Les connexions, jours actifs et actions débutent à l’ajout de cette page. Le temps actif compte les minutes avec au moins une requête. L’automatisation indique la dernière utilisation de la clé du compte et le nombre de statuts modifiés.",
    "Every check of every job board, as it happens. None of this is sent to users' Telegram chats, which receive job offers only.":
      "Chaque vérification de chaque site d’emploi, en direct. Rien de ceci n’est envoyé aux utilisateurs sur Telegram : ils ne reçoivent que des offres.",
    "Period": "Période",
    "4 days": "4 jours",
    "7 days": "7 jours",
    "30 days": "30 jours",
    "90 days": "90 jours",
    "Pause": "Pause",
    "Resume": "Reprendre",
    "Paused": "En pause",
    "Refresh": "Actualiser",
    "Connecting…": "Connexion…",
    "Job boards": "Sites d’emploi",
    "Select a board to see only its graphs, or a moment to see its checks.":
      "Choisissez un site pour ne voir que ses graphiques, ou un moment pour voir ses vérifications.",
    "Worked": "Réussi",
    "Partly refused": "Refusé en partie",
    "Failed": "Échec",
    "Waiting for the next check": "En attente du prochain passage",
    "Too many requests": "Trop de requêtes",
    "Blocked": "Bloqué",
    "Error": "Erreur",
    "Errors": "Erreurs",
    "No recent check": "Aucun passage récent",
    "worked": "réussis",
    "Show fewer boards": "Afficher moins de sites",
    "Show all boards": "Afficher tous les sites",
    "Graphs and checks of": "Graphiques et vérifications de",
    "New offers found": "Nouvelles offres trouvées",
    "New offers": "Nouvelles offres",
    "Checks refused or failed": "Vérifications refusées ou échouées",
    "Average answer time": "Temps de réponse moyen",
    "average answer time": "de réponse en moyenne",
    "new offers": "nouvelles offres",
    "checks worked": "vérifications réussies",
    "checks in this moment": "vérification à ce moment",
    "more than the period before": "de plus que la période précédente",
    "less than the period before": "de moins que la période précédente",
    "Same as the period before": "Identique à la période précédente",
    "Nothing to compare with yet": "Rien à comparer pour l’instant",
    "Latest checks": "Dernières vérifications",
    "Checks behind this moment": "Vérifications de ce moment",
    "Back to latest": "Revenir aux dernières",
    "No check in this moment. Boards are visited in turns.": "Aucune vérification à ce moment. Les sites sont visités à tour de rôle.",
    "No checks in this period. They appear as soon as the scanner runs.":
      "Aucune vérification sur cette période. Elles apparaissent dès que le scanner tourne.",
    "Show the graphs as a table": "Afficher les graphiques en tableau",
    "When": "Quand",
    "Checks": "Vérifications",
    "Day": "Jour",
    "Check history": "Historique des vérifications",
    "Active accounts per day": "Comptes actifs par jour",
    "Active accounts": "Comptes actifs",
    "Active minutes": "Minutes actives",
    "Active minutes, last 30 days": "Minutes actives, 30 derniers jours",
    "Offers opened": "Offres ouvertes",
    "Sign-ins": "Connexions",
    "Marked as applied": "Marquée comme postulée",
    "on the busiest day": "le jour le plus actif",
    "in total": "au total",
    "active accounts": "comptes actifs",
    "active minutes": "minutes actives",
    "sign-ins": "connexions",
    "offers opened": "offres ouvertes",
    "marked as applied": "candidatures",
    "actions": "actions",
    "Busiest hours": "Heures les plus actives",
    "Most active:": "Pic d’activité :",
    "Fewer": "Moins",
    "More actions": "Plus d’actions",
    "Most used features": "Fonctions les plus utilisées",
    "Actions in this period, all accounts together.": "Actions sur la période, tous comptes confondus.",
    "No actions recorded in this period.": "Aucune action enregistrée sur cette période.",
    "Opening offers": "Ouvrir des offres",
    "Searching the feed": "Chercher dans les offres",
    "Managing searches": "Gérer les recherches",
    "Asking for a check now": "Demander une vérification",
    "Marking as applied": "Marquer comme postulé",
    "Tracking applications": "Suivre des candidatures",
    "Companies and recruiters": "Entreprises et recruteurs",
    "Telegram set-up": "Réglages Telegram",
    "AI assistant requests": "Requêtes de l’assistant IA",
    "From alert to application": "De l’alerte à la candidature",
    "What happened to the alerts sent in this period.": "Ce que sont devenues les alertes envoyées sur la période.",
    "Alerts sent": "Alertes envoyées",
    "Opened": "Ouvertes",
    "Applied": "Postulées",
    "Latest actions": "Dernières actions",
    "Nobody is online right now.": "Personne n’est en ligne.",
    "Online now:": "En ligne :",
    "Signed in": "Connexion",
    "Signed out": "Déconnexion",
    "Created an account": "Compte créé",
    "Searched the feed": "Recherche dans les offres",
    "Opened an offer": "Offre ouverte",
    "Created a search": "Recherche créée",
    "Edited a search": "Recherche modifiée",
    "Deleted a search": "Recherche supprimée",
    "Asked for a check now": "Vérification demandée",
    "Added to tracking": "Ajoutée au suivi",
    "Starred a company": "Entreprise prioritaire ajoutée",
    "Blocked a recruiter": "Recruteur bloqué",
    "No activity recorded yet.": "Aucune activité pour l’instant.",
  });
  FR_PATTERNS.push(
    [/^Live, updated (\d+)s ago$/, (m) => `En direct, à jour il y a ${m[1]} s`],
    [/^Show all (\d+) boards$/, (m) => `Afficher les ${m[1]} sites`],
    [/^of ([\d\s.,\u202f\u00a0]+) checks$/, (m) => `sur ${m[1]} vérifications`],
    [/^([\d\s.,\u202f\u00a0]+) actions$/, (m) => `${m[1]} actions`],
    [/^([\d\s.,\u202f\u00a0]+) offers read$/, (m) => `${m[1]} offres lues`],
    [/^(\d+) of ([\d\s.,\u202f\u00a0]+) shown$/, (m) => `${m[1]} sur ${m[2]} affichées`],
  );
  applyLanguage();
  // Dates and numbers are written in the chosen language, so draw them again.
  $("language-toggle").addEventListener("click", () => {
    if (slice) slice.title = sliceTitle(Math.round((slice.since - timeline.since) / timeline.size));
    drawMonitoring();
    drawActivity();
  });

  return { openMonitoring, openActivity: runActivity, accountDays };
})();
