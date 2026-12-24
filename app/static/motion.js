// Micro-interactions. This layer only adds movement and press handling: every
// feature keeps working without it, and "reduce motion" turns the movement off.
const Motion = (() => {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const finePointer = matchMedia("(hover: hover) and (pointer: fine)");
  const HOLD_MS = 900;
  const SLIDE_MS = 450;

  // ---------- Lists that rebuild themselves wait for a press or a slide ----------
  let hold = null;
  let slidingUntil = 0;
  let idleTimer = null;
  const busy = () => Boolean(hold) || performance.now() < slidingUntil;
  function whenIdle(callback) {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => (busy() ? whenIdle(callback) : callback()), 100);
  }
  for (const type of ["click", "change"])
    document.addEventListener(
      type,
      (event) => {
        if (event.target.closest?.(".switch")) slidingUntil = performance.now() + SLIDE_MS;
      },
      true,
    );

  // ---------- Hold to confirm: [data-hold] buttons ignore a plain click ----------
  let pressed = null;
  let confirmed = null;
  function startHold(button) {
    cancelHold();
    pressed = button;
    button.classList.add("holding");
    hold = {
      button,
      timer: setTimeout(() => {
        button.classList.remove("holding");
        hold = null;
        confirmed = button;
        button.click();
        confirmed = null;
      }, HOLD_MS),
    };
  }
  function cancelHold() {
    if (!hold) return false;
    clearTimeout(hold.timer);
    hold.button.classList.remove("holding");
    hold = null;
    return true;
  }
  function releaseHold() {
    if (cancelHold()) toast("Hold the button to confirm.");
  }
  document.addEventListener("pointerdown", (event) => {
    const button = event.target.closest("[data-hold]");
    if (button && !button.disabled && event.button === 0) startHold(button);
  });
  document.addEventListener("pointermove", (event) => {
    if (!hold || hold.key) return;
    const box = hold.button.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom) cancelHold();
  });
  // The browser sends its own click right after the release: forget the press after it.
  const forgetPress = () => setTimeout(() => (pressed = null));
  document.addEventListener("pointerup", () => {
    releaseHold();
    forgetPress();
  });
  document.addEventListener("pointercancel", () => {
    cancelHold();
    forgetPress();
  });
  window.addEventListener("blur", cancelHold);
  document.addEventListener("contextmenu", (event) => {
    if (event.target.closest("[data-hold]") && hold) event.preventDefault();
  });
  document.addEventListener("keydown", (event) => {
    const button = event.target.closest?.("[data-hold]");
    if (!button || (event.key !== "Enter" && event.key !== " ")) return;
    event.preventDefault();
    if (event.repeat || button.disabled) return;
    startHold(button);
    hold.key = event.key;
  });
  document.addEventListener("keyup", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    if (event.target.closest?.("[data-hold]")) event.preventDefault();
    if (hold?.key) releaseHold();
    forgetPress();
  });
  document.addEventListener(
    "click",
    (event) => {
      const button = event.target.closest?.("[data-hold]");
      if (!button || confirmed === button) return;
      // No press before the click: a screen reader or voice control, which cannot hold.
      if (pressed !== button && confirm("Confirm this action?")) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    true,
  );

  // ---------- Tab pill: the front edge moves first, the back catches up ----------
  function glide(container, selector) {
    const pill = document.createElement("span");
    pill.className = "glide-pill";
    pill.setAttribute("aria-hidden", "true");
    container.prepend(pill);
    container.classList.add("has-glide");
    let current = null;
    let last = null;
    function place() {
      const item = container.querySelector(`${selector}.active`);
      // Hidden, or inside the phone's "More" sheet: not on this bar.
      if (!item || !item.offsetWidth || item.offsetParent !== container) {
        pill.hidden = true;
        current = null;
        return;
      }
      const box = {
        left: item.offsetLeft,
        top: item.offsetTop,
        right: container.clientWidth - item.offsetLeft - item.offsetWidth,
        bottom: container.clientHeight - item.offsetTop - item.offsetHeight,
      };
      if (last && current === item && Object.keys(box).every((side) => box[side] === last[side])) return;
      const animate = current && current !== item && !reduced.matches;
      const lead = "150ms", trail = "290ms";
      const forward = last && box.left >= last.left, down = last && box.top >= last.top;
      pill.style.transitionDuration = animate
        ? [forward ? trail : lead, forward ? lead : trail, down ? trail : lead, down ? lead : trail].join(", ")
        : "0s";
      for (const side of Object.keys(box)) pill.style[side] = `${box[side]}px`;
      pill.hidden = false;
      current = item;
      last = box;
    }
    new MutationObserver(place).observe(container, {
      subtree: true, attributes: true, attributeFilter: ["class"],
    });
    const resize = new ResizeObserver(place);
    resize.observe(container);
    container.querySelectorAll(selector).forEach((item) => resize.observe(item));
    place();
  }

  // ---------- Magnetic button: it leans toward the cursor, its label further ----------
  const MAGNETIC = '.primary[data-action="new-search"], .primary[data-magnet]';
  const REACH = 32;
  let pulled = null;
  let magnetFrame = 0;
  function release(button) {
    button.classList.remove("pulled");
    button.style.removeProperty("--mx");
    button.style.removeProperty("--my");
  }
  function pull(x, y) {
    let target = null;
    for (const button of document.querySelectorAll(MAGNETIC)) {
      if (!button.offsetWidth) continue;
      // The layout box, without the current lean, so the pull does not feed itself.
      const box = button.getBoundingClientRect();
      const leanX = parseFloat(button.style.getPropertyValue("--mx")) || 0;
      const leanY = parseFloat(button.style.getPropertyValue("--my")) || 0;
      const dx = x - (box.left - leanX + box.width / 2);
      const dy = y - (box.top - leanY + box.height / 2);
      if (Math.abs(dx) > box.width / 2 + REACH || Math.abs(dy) > box.height / 2 + REACH) continue;
      if (!button.querySelector(".magnet-label")) {
        const label = document.createElement("span");
        label.className = "magnet-label";
        label.append(...button.childNodes);
        button.append(label);
      }
      button.classList.add("pulled");
      button.style.setProperty("--mx", `${(dx * 0.12).toFixed(1)}px`);
      button.style.setProperty("--my", `${(dy * 0.18).toFixed(1)}px`);
      target = button;
      break;
    }
    if (pulled && pulled !== target) release(pulled);
    pulled = target;
  }
  document.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "mouse" || !finePointer.matches || reduced.matches) return;
    cancelAnimationFrame(magnetFrame);
    magnetFrame = requestAnimationFrame(() => pull(event.clientX, event.clientY));
  });
  document.documentElement.addEventListener("pointerleave", () => {
    cancelAnimationFrame(magnetFrame);
    if (pulled) release(pulled);
    pulled = null;
  });

  // ---------- Popups grow from the button that opened them ----------
  let trigger = null;
  document.addEventListener(
    "click",
    (event) => {
      const source = event.target.closest?.("button, a, summary");
      if (!source) return;
      const box = source.getBoundingClientRect();
      trigger = { x: box.left + box.width / 2, y: box.top + box.height / 2, at: performance.now() };
    },
    true,
  );
  function growFromTrigger(dialog) {
    // Some popups load their data first; one that opens by itself has no button to grow from.
    if (reduced.matches || !trigger || performance.now() - trigger.at > 3000) return;
    const box = dialog.getBoundingClientRect();
    dialog.style.transformOrigin = `${trigger.x - box.left}px ${trigger.y - box.top}px`;
    dialog.animate(
      [{ transform: "scale(0.15)", opacity: 0 }, { opacity: 1, offset: 0.5 }, { transform: "none", opacity: 1 }],
      { duration: 260, easing: "cubic-bezier(0.2, 0.9, 0.25, 1)" },
    );
    trigger = null;
  }
  const dialogs = new MutationObserver((records) => {
    for (const { target } of records) if (target.open) growFromTrigger(target);
  });
  document.querySelectorAll("dialog").forEach((dialog) =>
    dialogs.observe(dialog, { attributes: true, attributeFilter: ["open"] }),
  );

  // ---------- Menus grow from the button that opened them ----------
  function menu(button, panel, { hide = "hidden" } = {}) {
    const isOpen = () => button.getAttribute("aria-expanded") === "true";
    function set(open, focus = false) {
      if (open === isOpen()) return;
      button.setAttribute("aria-expanded", String(open));
      if (hide === "hidden") panel.hidden = !open;
      else panel.classList.toggle(hide, open);
      if (!open) return focus && button.focus();
      if (focus) panel.querySelector("button:not(.hidden)")?.focus();
      if (reduced.matches) return;
      const from = button.getBoundingClientRect(), box = panel.getBoundingClientRect();
      panel.style.transformOrigin =
        `${from.left + from.width / 2 - box.left}px ${from.top + from.height / 2 - box.top}px`;
      panel.animate(
        [{ transform: "scale(0.3)", opacity: 0 }, { transform: "none", opacity: 1 }],
        { duration: 180, easing: "cubic-bezier(0.2, 0.9, 0.25, 1)" },
      );
    }
    // A click made with the keyboard has no pointer detail: move the focus inside.
    button.addEventListener("click", (event) => set(!isOpen(), event.detail === 0));
    document.addEventListener("click", (event) => {
      if (isOpen() && !button.contains(event.target)) set(false);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && isOpen()) set(false, true);
    });
    for (const area of [button, panel])
      area.addEventListener("focusout", (event) => {
        const next = event.relatedTarget;
        if (next && !panel.contains(next) && !button.contains(next)) set(false);
      });
  }

  // ---------- Shine: a soft light under the cursor; one sweep per card on touch ----------
  const SHINY = ".job, .search-card, .tracking-card, .panel, .step";
  let lit = null;
  let shineFrame = 0;
  let pointer = null;
  function light() {
    const card = pointer && document.elementFromPoint(pointer.x, pointer.y)?.closest(SHINY);
    if (lit && lit !== card) lit.classList.remove("lit");
    lit = card || null;
    if (!card) return;
    const box = card.getBoundingClientRect();
    card.style.setProperty("--sx", `${(pointer.x - box.left).toFixed(0)}px`);
    card.style.setProperty("--sy", `${(pointer.y - box.top).toFixed(0)}px`);
    card.classList.add("lit");
  }
  function moveLight(event) {
    if (event.pointerType !== "mouse" || !finePointer.matches || reduced.matches) return;
    pointer = { x: event.clientX, y: event.clientY };
    cancelAnimationFrame(shineFrame);
    shineFrame = requestAnimationFrame(light);
  }
  document.addEventListener("pointermove", moveLight, { passive: true });
  document.documentElement.addEventListener("pointerleave", () => {
    pointer = null;
    light();
  });
  const swept = new Set();
  const cardName = (card) =>
    card.querySelector("[data-job-open], [data-tracking-edit], [data-id]")?.outerHTML.slice(0, 160) ||
    card.querySelector("h2, h3")?.textContent || "";
  const sweeper = new IntersectionObserver((entries) => {
    for (const { target, isIntersecting } of entries) {
      if (!isIntersecting) continue;
      sweeper.unobserve(target);
      const name = cardName(target);
      if (swept.has(name)) continue;
      swept.add(name);
      target.classList.add("sweep");
      setTimeout(() => target.classList.remove("sweep"), 320);
    }
  }, { threshold: 0.5 });
  function watchCards(root) {
    if (finePointer.matches || reduced.matches || !root.querySelectorAll) return;
    if (root.matches?.(SHINY)) sweeper.observe(root);
    root.querySelectorAll(SHINY).forEach((card) => sweeper.observe(card));
  }
  new MutationObserver((records) => {
    for (const record of records) record.addedNodes.forEach(watchCards);
    // A list rebuilt under a still cursor keeps its light.
    if (lit && !lit.isConnected) light();
  }).observe(document.body, { childList: true, subtree: true });
  watchCards(document.body);

  // ---------- Buttons: loading, then done, for every change sent to the server ----------
  let asked = null;
  let askedAt = 0;
  const askedBy = (button) => {
    asked = button?.closest?.(".primary, .secondary") || null;
    askedAt = performance.now();
  };
  document.addEventListener("click", (event) => askedBy(event.target), true);
  document.addEventListener(
    "submit",
    (event) => {
      if (event.submitter?.getAttribute("aria-busy") === "true") {
        // Already on its way: a second press must not send it twice.
        event.preventDefault();
        event.stopImmediatePropagation();
        return;
      }
      askedBy(event.submitter);
    },
    true,
  );
  function work(answer) {
    const button = asked;
    if (!button || performance.now() - askedAt > 1500 || button.dataset.searchAction === "check") return answer;
    const slow = setTimeout(() => button.classList.add("is-working"), 150);
    button.classList.remove("is-done");
    button.setAttribute("aria-busy", "true");
    const settle = (done) => {
      clearTimeout(slow);
      button.classList.remove("is-working");
      button.removeAttribute("aria-busy");
      if (!done) return;
      button.classList.add("is-done");
      setTimeout(() => button.classList.remove("is-done"), 900);
    };
    answer.then(() => settle(true), () => settle(false));
    return answer;
  }

  // ---------- Skeleton handoff: the shimmer uncovers the offers as it passes ----------
  const stage = document.getElementById("jobs-stage");
  let skeletonTimer = null;
  let revealTimer = null;
  function showSkeleton(delay = 0) {
    clearTimeout(skeletonTimer);
    skeletonTimer = setTimeout(() => {
      clearTimeout(revealTimer);
      stage.classList.remove("revealing");
      stage.classList.add("loading");
    }, delay);
  }
  function revealContent() {
    clearTimeout(skeletonTimer);
    if (!stage.classList.contains("loading")) return;
    stage.classList.remove("loading");
    if (reduced.matches) return;
    stage.classList.add("revealing");
    revealTimer = setTimeout(() => stage.classList.remove("revealing"), 290);
  }

  // ---------- Button to progress: the button is the bar while the work runs ----------
  function progress(button) {
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    button.style.setProperty("--progress", "0");
    button.classList.add("is-progress");
    return {
      set: (share) => button.style.setProperty("--progress", String(Math.min(1, Math.max(0, share)))),
      finish: async (message) => {
        const label = button.dataset.label;
        const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
        await wait(350);
        button.textContent = message;
        button.classList.remove("is-progress");
        await wait(1600);
        button.textContent = label;
        button.removeAttribute("aria-busy");
        button.disabled = false;
      },
    };
  }

  glide(document.querySelector(".feed-tabs"), "button");
  glide(document.querySelector(".sidebar nav"), ".nav-item");
  menu(document.getElementById("account-toggle"), document.getElementById("account-menu"));
  menu(document.getElementById("nav-more-toggle"), document.getElementById("nav-more"), { hide: "open" });
  return { busy, whenIdle, showSkeleton, revealContent, progress, work, reduced, finePointer };
})();
