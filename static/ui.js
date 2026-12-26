export const $ = (id) => document.getElementById(id);
export function el(tag, cls, ...children) {
  const n = document.createElement(tag);
  n.className = cls;
  n.append(...children);
  return n;
}
const icons = {
  bag: "M5 7h14l1 14H4L5 7Zm4 2V5a3 3 0 016 0v4",
  pin: "M12 22C8 17 4 13 4 9a8 8 0 0116 0c0 4-4 8-8 13Zm0-10a3 3 0 100-6 3 3 0 000 6",
  down: "m6 9 6 6 6-6",
  close: "M6 6l12 12M6 18 18 6",
  back: "m11 5-7 7 7 7M4 12h17",
  right: "M4 12h16m-7-7 7 7-7 7",
  person: "M16 8a4 4 0 11-8 0 4 4 0 018 0ZM4 21a8 7 0 0116 0",
  group:
    "M14 8a4 4 0 11-8 0 4 4 0 018 0ZM2 21v-2a7.5 6 0 0115 0v2H2M17 4a4 4 0 010 8m2 3q4 1 3 6",
  send: "m2 10 20-8-8 20-4-8-8-4Zm8 4L22 2",
  mic: "M9 5a3 3 0 016 0v7a3 3 0 01-6 0V5ZM5 11v1a7 7 0 0014 0v-1M12 19v3m-3 0h6",
  clock: "M21 12a9 9 0 11-18 0 9 9 0 0118 0Zm-9-5v5l4 2",
  spice: "M15 6q-2 12-13 13c7 5 18-1 19-11-1-3-4-3-6-2Zm3-1q1-3-2-3",
  heart: "M12 21 3 12C-2 5 7 0 12 6c5-6 14-1 9 6Z",
  check: "m4 12 5 5 11-11",
  tick: "m1 13 4 4 10-11M10 15l2 2 10-11",
  edit: "M14 6l4 4M4 20l5-1L21 7l-4-4L5 15Z",
  shield: "m12 2 9 4v6q-1 7-9 10-8-3-9-10V6Zm-4 9 3 3 5-5",
  wallet: "M21 8H5a2 2 0 010-4l12-2v5M3 6v14h18V8m0 4h-6v4h6",
  leaf: "M4 20 15 9M6 18Q-1 7 21 3q-1 22-15 15",
  food: "M4 3v6q0 4 6 2l1-2V3M7.5 3v18M19 21V3q-5 1-5 12h5",
  bolt: "M14 2 4 14h7l-1 8 10-13h-7Z",
  grid: "M4 5h2v2H4zm7 0h2v2h-2zm7 0h2v2h-2zM4 12h2v2H4zm7 0h2v2h-2zm7 0h2v2h-2zM4 19h2v2H4zm7 0h2v2h-2zm7 0h2v2h-2z",
  plus: "M4 12h16M12 4v16",
  minus: "M4 12h16",
  sound: "M3 9h4l6-5v16l-6-5H3ZM17 9q3 3 0 6m3-9q5 6 0 12",
};
export function icon(id) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  n.setAttribute("viewBox", "0 0 24 24");
  n.setAttribute("aria-hidden", "true");
  n.classList.add("icon", id === "back" ? "backArrow" : id);
  const path = document.createElementNS(n.namespaceURI, "path");
  path.setAttribute("d", icons[id]);
  n.append(path);
  return n;
}
document
  .querySelectorAll("[data-icon]")
  .forEach((n) => n.replaceWith(icon(n.dataset.icon)));
export function btn(label, fn, cls = "", symbol) {
  const b = el("button", cls, label);
  b.type = "button";
  b.onclick = fn;
  if (symbol) b.prepend(icon(symbol));
  return b;
}
export function pose(img, state = "") {
  img.dataset.pose = state;
  img.src =
    "/static/assets/genie" +
    (state ? "-" + state : "") +
    (document.documentElement.classList.contains("paused") ? "-still" : "") +
    ".svg";
}
export function genie(state = "") {
  const img = el("img", "mascot");
  img.alt = "";
  pose(img, state);
  return img;
}
export const money = (n) => "₹" + n.toLocaleString("en-IN");
export const diets = {
  veg: "Vegetarian",
  nonveg: "Non-vegetarian",
  jain: "Jain",
  eggetarian: "Eggetarian",
  egg: "Egg",
};
export function dietary(d) {
  return (
    diets[d.veg_type] +
    (d.jain_friendly && d.veg_type === "veg" ? " · Jain" : "")
  );
}
export function allergies(d) {
  return d.allergens?.length
    ? "Contains " + d.allergens.map((x) => x.replaceAll("_", " ")).join(", ")
    : "No allergens listed";
}
export function name(d) {
  const dot = el("span", "diet " + d.veg_type);
  dot.title = dietary(d);
  dot.append(el("span", "sr", dietary(d)));
  return el("h3", "dishName", dot, el("span", "", d.name));
}
let art = {};
let hiddenArt = new Set();
// Suppress ambiguous decorative garnishes for restricted profiles.
// Food eligibility and labels always come from commerce.
export function setArtPreferences(profile, limits = {}) {
  hiddenArt = new Set();
  const excluded = new Set([
    ...profile.allergens,
    ...(limits.exclude_allergens || []),
  ]);
  if (excluded.has("tree_nut"))
    for (const family of [
      "rasmalai",
      "rava-upma",
      "gulab-jamun",
      "chocolate-brownie",
    ])
      hiddenArt.add(family + ".webp");
  if (excluded.has("peanut")) hiddenArt.add("lemon-rice.webp");
  if (profile.diet === "jain" || limits.diet === "jain")
    for (const family of [
      "chole-bhature",
      "pav-bhaji",
      "paneer-tikka-salad",
      "bhel-puri",
      "sprouts-chaat",
    ])
      hiddenArt.add(family + ".webp");
}
export const loadArt = fetch("/static/assets/dish-art.json")
  .then((r) => r.json())
  .then((a) => (art = a))
  .catch(() => {});
export function photo(d, cls = "") {
  const img = el("img", "photo " + cls);
  img.alt = "";
  img.decoding = "async";
  img.loading = "lazy";
  const key = art[d.id];
  img.onerror = () => {
    img.onerror = null;
    img.src = "/static/assets/placeholder.svg";
  };
  img.src =
    "/static/assets/" +
    (/^[a-z-]+\.webp$/.test(key) && !hiddenArt.has(key)
      ? key
      : "placeholder.svg");
  return img;
}
export const stamp = (o) => "#TG" + o.order_id.slice(-6).toUpperCase();
export const statuses = {
  PLACED: "Order placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};
export function notice(text) {
  clearTimeout(notice.timer);
  $("toast").textContent = text;
  $("toast").hidden = false;
  notice.timer = setTimeout(() => ($("toast").hidden = true), 5000);
}
export function announce(text) {
  $("announce").textContent = text;
}
export function sheet(title, ...nodes) {
  $("sheetTitle").textContent = title;
  $("problem").textContent = "";
  $("content").replaceChildren(...nodes);
  if (!$("sheet").open) $("sheet").showModal();
  $("sheet").scrollTop = 0;
}
export function close() {
  $("sheet").close();
}
$("close").onclick = close;
export function error(err) {
  if (err.name === "AbortError") return;
  const text =
    err instanceof TypeError
      ? "Connection unavailable. Check your connection and refresh."
      : err.message;
  if ($("sheet").open) $("problem").textContent = text;
  else notice(text);
}
export function field(label, type = "text", value = "", options = null) {
  const n = el(options ? "select" : "input", "");
  if (options)
    for (const [key, text] of Object.entries(options))
      n.add(new Option(text, key));
  else n.type = type;
  n.value = value;
  return { node: el("label", "field", label, n), input: n };
}
export function confirmSheet(title, detail, action, fn) {
  sheet(
    title,
    el("p", "", detail),
    btn(
      action,
      () => {
        close();
        fn();
      },
      "primary",
    ),
    btn("Go back", close, "outline"),
  );
}
export function summary(d) {
  return [
    d.restaurant,
    d.cuisine,
    dietary(d),
    d.rating ? "★ " + d.rating : "",
    d.eta_minutes ? d.eta_minutes + " min" : "",
    "Spice " + d.spice_level + "/5",
    allergies(d),
  ]
    .filter(Boolean)
    .join(" · ");
}
export function details(d, action) {
  sheet(
    d.name,
    photo(d, "detail"),
    el("h3", "", money(d.price)),
    el("p", "", summary(d)),
    el(
      "small",
      "",
      "Images are illustrative. Tags cannot guarantee absence of kitchen cross-contact.",
    ),
    action,
  );
}
