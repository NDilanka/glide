"use strict";

window.installCursor = function installCursor(figure, canvas) {
  const layer = document.createElement("div");
  layer.setAttribute("aria-hidden", "true");
  Object.assign(layer.style, {
    position: "absolute", pointerEvents: "none", overflow: "hidden",
    borderRadius: getComputedStyle(canvas).borderRadius
  });
  if (getComputedStyle(figure).position === "static") figure.style.position = "relative";
  figure.append(layer);

  const pointer = document.createElement("span");
  pointer.className = "glide-cursor";
  pointer.hidden = true;
  Object.assign(pointer.style, {
    position: "absolute", width: "23px", height: "29px", pointerEvents: "none",
    filter: "drop-shadow(0 1px 2px #16362fa8)"
  });
  const arrow = document.createElement("span");
  Object.assign(arrow.style, {
    position: "absolute", inset: "0", background: "#fff",
    clipPath: "polygon(0 0, 98% 55%, 58% 63%, 74% 89%, 53% 100%, 36% 72%, 12% 95%)"
  });
  const fill = arrow.cloneNode();
  Object.assign(fill.style, {inset: "3px 4px 3px 2px", background: "#08634f"});
  arrow.append(fill);
  pointer.append(arrow);
  layer.append(pointer);

  function fit() {
    const content = canvas.getBoundingClientRect();
    const parent = figure.getBoundingClientRect();
    layer.style.left = (content.left - parent.left - figure.clientLeft + figure.scrollLeft) + "px";
    layer.style.top = (content.top - parent.top - figure.clientTop + figure.scrollTop) + "px";
    layer.style.width = content.width + "px";
    layer.style.height = content.height + "px";
  }
  const layout = new ResizeObserver(fit);
  layout.observe(canvas);
  layout.observe(figure);
  fit();

  // Positions are fractions of the canvas. Speed is canvas diagonals per second.
  const speeds = {slow: 0.35, balanced: 0.75, fast: 1.5};
  let speed = speeds.balanced;
  let x = 0.5;
  let y = 0.72;
  let goal = null;
  let frame = null;
  let lastTime = 0;
  let paused = false;
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

  function paint() {
    pointer.style.left = (100 * x) + "%";
    pointer.style.top = (100 * y) + "%";
  }
  function cancelMotion() {
    if (frame !== null) cancelAnimationFrame(frame);
    frame = null;
    goal = null;
  }
  function arrive() {
    [x, y] = goal;
    paint();
    cancelMotion();
  }
  function advance(now) {
    frame = null;
    if (!goal || paused) return;
    const width = canvas.width;
    const height = canvas.height;
    const distance = Math.hypot((goal[0] - x) * width, (goal[1] - y) * height);
    // After a stalled frame, keep motion visible and interruptible.
    const seconds = Math.max(0, Math.min(50, now - lastTime)) / 1000;
    const step = Math.hypot(width, height) * speed * seconds;
    if (reducedMotion.matches || step >= distance) {
      arrive();
      return;
    }
    x += (goal[0] - x) * step / distance;
    y += (goal[1] - y) * step / distance;
    paint();
    lastTime = now;
    frame = requestAnimationFrame(advance);
  }

  function clear() {
    cancelMotion();
    pointer.hidden = true;
  }
  function aim(box) {
    if (paused) return;
    if (!Array.isArray(box) || box.length !== 4 || !box.every(Number.isFinite)) {
      clear();
      return;
    }
    const [left, top, right, bottom] = box;
    if (left < 0 || top < 0 || left >= right || top >= bottom ||
        right > canvas.width || bottom > canvas.height) {
      clear();
      return;
    }
    goal = [(left + right) / (2 * canvas.width), (top + bottom) / (2 * canvas.height)];
    pointer.hidden = false;
    if (reducedMotion.matches) {
      arrive();
    } else if (frame === null) {
      paint();
      lastTime = performance.now();
      frame = requestAnimationFrame(advance);
    }
  }
  function stop() {
    cancelMotion();
    paused = true;
  }
  function takeover() {
    if (paused || pointer.hidden) return;
    stop();
    figure.dispatchEvent(new CustomEvent("glide-takeover", {bubbles: true}));
  }
  figure.addEventListener("pointermove", takeover, {passive: true});
  figure.addEventListener("pointerdown", takeover, {passive: true});
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" || event.target.closest?.("input,select,button,textarea")) return;
    takeover();
  }, {capture: true, passive: true});
  reducedMotion.addEventListener("change", () => {
    if (reducedMotion.matches && goal) arrive();
  });

  return {
    aim, clear, stop,
    resume() { paused = false; },
    speed(value) {
      if (!Object.hasOwn(speeds, value)) throw new RangeError("Unknown cursor speed");
      speed = speeds[value];
    },
    get paused() { return paused; }
  };
};
