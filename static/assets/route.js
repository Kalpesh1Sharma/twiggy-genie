// One instance per container. Update from authenticated status events.
// Fraction is optional visual progress through the transit stage only.
export function createRoute(host, base = "assets/", restaurant = "Restaurant") {
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", "0 0 1586 992");
  svg.style.cssText = "display:block;width:100%;height:auto";
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("preserveAspectRatio", "xMidYMid slice");
  function make(tag, props) {
    const n = document.createElementNS(svgNS, tag);
    for (const [k, v] of Object.entries(props)) n.setAttribute(k, v);
    svg.append(n);
    return n;
  }
  make("image", { href: base + "map.webp", width: 1586, height: 992 });
  const d =
    "M155 522 C311 508 348 570 545 572 S930 551 1152 609 L1271 635 Q1284 596 1350 550";
  for (const [color, w] of [
    ["white", 29],
    ["#ff570c", 16],
  ])
    make("path", {
      d,
      fill: "none",
      stroke: color,
      "stroke-width": w,
      "stroke-linecap": "round",
    });
  const path = svg.lastChild;
  for (const [x, y] of [
    [155, 522],
    [1350, 550],
  ])
    make("circle", {
      cx: x,
      cy: y,
      r: 24,
      fill: "#ff570c",
      stroke: "white",
      "stroke-width": 10,
    });
  for (const [x, y, shape] of [
    [
      155,
      522,
      "M-17 -78v14q0 9 9 9t9-9v-14m-9 23v19M14-78v42m0-42q-12 6-10 24h10",
    ],
    [1350, 550, "M-21-59L0-78l21 19M-16-61v24h32v-24M0-37v-13"],
  ]) {
    const g = make("g", { transform: "translate(" + x + " " + y + ")" });
    const pin = make("path", {
      d: "M0 0 Q-42-31 -42-57 A42 42 0 1 1 42-57 Q42-31 0 0Z",
      fill: "#fd5004",
      stroke: "white",
      "stroke-width": 6,
    });
    g.append(pin);
    g.append(
      make("path", {
        d: shape,
        fill: "none",
        stroke: "white",
        "stroke-width": 6,
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      }),
    );
  }
  // Keep labels below the road in map coordinates, away from the moving rider.
  for (const [x, y, text] of [
    [70, 627, restaurant],
    [1170, 674, "Delivery"],
  ]) {
    const width = Math.min(740, Math.max(310, 32 * text.length + 54));
    make("rect", {
      x,
      y,
      width,
      height: 86,
      rx: 36,
      fill: "#fffdf8",
      stroke: "#e9bd9e",
      "stroke-width": 4,
    });
    const title = make("text", {
      x: x + width / 2,
      y: y + 60,
      "text-anchor": "middle",
      fill: "#351c14",
      "font-size": 50,
      "font-weight": 700,
      "font-family": "Segoe UI, sans-serif",
    });
    title.textContent = text;
    if (title.getComputedTextLength() > width - 32) {
      title.setAttribute("textLength", width - 32);
      title.setAttribute("lengthAdjust", "spacingAndGlyphs");
    }
  }
  const rider = make("image", {
    href: base + "rider.svg",
    width: 195,
    height: 152,
  });
  host.replaceChildren(svg);
  let frame = 0,
    position = 0;
  function set(status, fraction = 0) {
    cancelAnimationFrame(frame);
    rider.style.display = ["OUT_FOR_DELIVERY", "DELIVERED"].includes(status)
      ? ""
      : "none";
    const target =
      status === "DELIVERED"
        ? 1
        : status === "OUT_FOR_DELIVERY"
          ? Math.min(0.94, Math.max(0.04, Number(fraction) || 0))
          : 0;
    const start = performance.now(),
      from = position;
    function draw(now) {
      const t =
        status !== "OUT_FOR_DELIVERY" ||
        document.documentElement.classList.contains("paused") ||
        matchMedia("(prefers-reduced-motion: reduce)").matches
          ? 1
          : Math.min(1, Math.max(0, (now - start) / 950));
      position = from + (target - from) * t * (2 - t);
      const p = path.getPointAtLength(position * path.getTotalLength());
      rider.setAttribute(
        "transform",
        "translate(" + (p.x - 96) + " " + (p.y - 135) + ")",
      );
      if (t < 1) frame = requestAnimationFrame(draw);
    }
    draw(start);
  }
  set("PLACED");
  return {
    set,
    destroy() {
      cancelAnimationFrame(frame);
      svg.remove();
    },
  };
}
