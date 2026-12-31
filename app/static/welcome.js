// The signed-out welcome page: real screens that match the theme and language,
// a window that turns toward the mouse, and one card to play with.
(() => {
  const root = document.documentElement;

  // ---------- Screens ----------
  function showScreens() {
    const theme = root.dataset.theme === "light" ? "light" : "dark";
    const language = root.lang === "fr" ? "fr" : "en";
    for (const image of document.querySelectorAll("[data-shot]")) {
      const url = `/static/screens/${image.dataset.shot}-${theme}-${language}.webp`;
      const attribute = image.tagName === "SOURCE" ? "srcset" : "src";
      if (image.getAttribute(attribute) !== url) image.setAttribute(attribute, url);
    }
  }
  function openWelcome() {
    if (root.classList.contains("signed-out")) showScreens();
  }
  document.addEventListener("jw-look", openWelcome);
  new MutationObserver(openWelcome).observe(root, { attributes: true, attributeFilter: ["class"] });
  openWelcome();

  // ---------- The video: nothing of it is downloaded before someone asks to watch ----------
  const film = $("film");
  const cover = film.querySelector(".film-cover");
  let player = null;
  function watchFilm() {
    film.scrollIntoView({ behavior: Motion.reduced.matches ? "auto" : "smooth", block: "center" });
    if (!player) {
      player = document.createElement("video");
      Object.assign(player, { controls: true, playsInline: true, src: film.dataset.src });
      player.setAttribute("aria-label", "Job Watcher in 59 seconds");
      cover.hidden = true;
      film.append(player);
    }
    player.focus({ preventScroll: true });
    player.play().catch(() => {}); // The controls stay there if the browser refuses.
  }
  for (const button of document.querySelectorAll("[data-film]")) button.addEventListener("click", watchFilm);
  // Signing in or signing up stops the sound.
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-auth]")) player?.pause();
  });
  new MutationObserver(() => {
    if (!root.classList.contains("signed-out")) player?.pause();
  }).observe(root, { attributes: true, attributeFilter: ["class"] });

  // ---------- The list of sites comes from the app, so it is always the real one ----------
  const boards = ["linkedin", "hellowork", "wttj", "francetravail", "jobteaser", "polytech", "quirecrute", "stationf"];
  $("welcome-boards").textContent = boards.map(sourceName).join(", ");
  $("welcome-employers").textContent = employerSources.map(sourceName).sort().join(", ");

  // ---------- Tilt: the window turns a few degrees toward the mouse ----------
  const frame = $("hero-window");
  const stage = document.querySelector(".hero");
  let tiltFrame = 0;
  stage.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "mouse" || Motion.reduced.matches || drag) return;
    cancelAnimationFrame(tiltFrame);
    tiltFrame = requestAnimationFrame(() => {
      const box = stage.getBoundingClientRect();
      const x = (event.clientX - box.left) / box.width - 0.5;
      const y = (event.clientY - box.top) / box.height - 0.5;
      frame.style.setProperty("--turn-y", `${(x * 7).toFixed(2)}deg`);
      frame.style.setProperty("--turn-x", `${(-y * 5).toFixed(2)}deg`);
    });
  });
  stage.addEventListener("pointerleave", () => {
    cancelAnimationFrame(tiltFrame);
    frame.style.removeProperty("--turn-y");
    frame.style.removeProperty("--turn-x");
  });

  // ---------- The offer card: drag it and it swings back, press it and it flips ----------
  const card = $("offer-card");
  const [front, back] = card.querySelectorAll(".offer-face");
  let drag = null;
  let dragged = false;
  let loop = 0;
  const at = { x: 0, y: 0, angle: 0, vx: 0, vy: 0, spin: 0 };
  function draw() {
    card.style.transform =
      `translate(${at.x.toFixed(1)}px, ${at.y.toFixed(1)}px) rotate(${at.angle.toFixed(2)}deg)`;
  }
  function settle() {
    if (Motion.reduced.matches) {
      Object.assign(at, { x: 0, y: 0, angle: 0, vx: 0, vy: 0, spin: 0 });
      return draw();
    }
    let last = performance.now();
    const step = (now) => {
      // Fixed small steps keep the spring stable on slow screens.
      for (let left = Math.min(now - last, 64); left > 0; left -= 8) {
        const dt = Math.min(left, 8) / 1000;
        at.vx += (-170 * at.x - 15 * at.vx) * dt;
        at.vy += (-170 * at.y - 15 * at.vy) * dt;
        at.spin += (-190 * at.angle - 9 * at.spin) * dt;
        at.x += at.vx * dt;
        at.y += at.vy * dt;
        at.angle += at.spin * dt;
      }
      last = now;
      const still = Math.hypot(at.x, at.y, at.angle) < 0.3 && Math.hypot(at.vx, at.vy, at.spin) < 6;
      if (still) Object.assign(at, { x: 0, y: 0, angle: 0, vx: 0, vy: 0, spin: 0 });
      draw();
      if (!still) loop = requestAnimationFrame(step);
    };
    loop = requestAnimationFrame(step);
  }
  card.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    cancelAnimationFrame(loop);
    dragged = false;
    drag = { x: event.clientX - at.x, y: event.clientY - at.y, startX: event.clientX, startY: event.clientY,
             lastX: event.clientX, lastY: event.clientY, time: event.timeStamp };
  });
  card.addEventListener("pointermove", (event) => {
    if (!drag) return;
    if (!dragged) {
      if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 6) return;
      dragged = true;
      card.setPointerCapture(event.pointerId);
      card.classList.add("dragging");
    }
    const dt = Math.max(1, event.timeStamp - drag.time) / 1000;
    at.vx = (event.clientX - drag.lastX) / dt;
    at.vy = (event.clientY - drag.lastY) / dt;
    at.x = event.clientX - drag.x;
    at.y = event.clientY - drag.y;
    const lean = Motion.reduced.matches ? 0 : Math.max(-16, Math.min(16, at.vx * 0.012));
    at.angle += (lean - at.angle) * 0.25;
    Object.assign(drag, { lastX: event.clientX, lastY: event.clientY, time: event.timeStamp });
    draw();
  });
  const drop = () => {
    if (!drag) return;
    drag = null;
    card.classList.remove("dragging");
    if (dragged) settle();
  };
  card.addEventListener("pointerup", drop);
  card.addEventListener("pointercancel", drop);
  card.addEventListener("click", () => {
    if (dragged) return (dragged = false);
    const flipped = card.getAttribute("aria-pressed") !== "true";
    card.setAttribute("aria-pressed", String(flipped));
    front.setAttribute("aria-hidden", String(flipped));
    back.setAttribute("aria-hidden", String(!flipped));
  });
})();
