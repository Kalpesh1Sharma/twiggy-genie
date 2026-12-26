import {
  $,
  el,
  btn,
  photo,
  money,
  stamp,
  statuses,
  notice,
  announce,
  confirmSheet,
  error,
  pose,
} from "./ui.js";
import { api, request, events } from "./transport.js";
import { createRoute } from "./assets/route.js";

const stages = Object.keys(statuses).slice(0, 5);
const terminal = (s) => ["CANCELLED", "DELIVERED"].includes(s);
let controller,
  route,
  timer,
  retry,
  observed = 0,
  base = 0,
  visible = false,
  connection = "",
  requestVersion = 0;
export let active = null;
export const currentId = () => sessionStorage.activeOrder || null;
function disconnect() {
  controller?.abort();
  clearTimeout(retry);
  clearInterval(timer);
  requestVersion++;
}
export function leaveTracking() {
  visible = false;
  $("headline").classList.remove("arrived");
  route?.destroy();
  route = null;
  clearInterval(timer);
}
export function stopTracking() {
  disconnect();
  leaveTracking();
  active = null;
}
export function showTracking() {
  visible = true;
  if (active) render();
  else if (!currentId())
    $("headline").textContent = "Choose an order in Orders";
}
export async function watch(id, seed) {
  if (!id) return;
  disconnect();
  if (id !== active?.order_id) {
    active = null;
    $("headline").classList.remove("arrived");
    $("progress").replaceChildren();
    $("reference").textContent = "";
    $("mapStatus").textContent = "Checking…";
    $("headline").textContent = "Checking your order…";
    route?.destroy();
    route = null;
  }
  sessionStorage.activeOrder = id;
  if (seed && seed.order_id === id) update(seed);
  if (document.hidden) return;
  const v = requestVersion;
  const signal = (controller = new AbortController()).signal;
  async function connect(attempt) {
    if (signal.aborted || v !== requestVersion) return;
    try {
      const response = await request(
        "track_order",
        { order_id: id },
        "POST",
        signal,
      );
      const order = await response.json();
      if (signal.aborted || order.order_id !== id) return;
      connection = "";
      update(order, Date.parse(response.headers.get("date")) / 1000);
      if (terminal(active.status)) return;
      const stream = await request(
        "events/" + encodeURIComponent(id),
        null,
        "GET",
        signal,
      );
      await events(stream, (e) => {
        if (signal.aborted || !Object.hasOwn(statuses, e.status)) return;
        update({ ...active, status: e.status }, e.server_time);
      });
      if (!terminal(active.status)) throw Error("Stream ended");
    } catch (err) {
      if (signal.aborted || v !== requestVersion || terminal(active?.status))
        return;
      connection =
        attempt < 3 ? "Reconnecting…" : "Updates paused. Refresh status.";
      if (visible) {
        if (active) render();
        else
          $("progress").replaceChildren(
            el("p", "", connection),
            btn("Refresh status", () => watch(id), "outline"),
          );
      }
      if (attempt < 3)
        retry = setTimeout(() => connect(attempt + 1), 1000 * 2 ** attempt);
    }
  }
  await connect(0);
}
function update(order, serverNow) {
  const previous = active?.status;
  if (
    previous &&
    ((terminal(previous) && previous !== order.status) ||
      (order.status !== "CANCELLED" &&
        stages.indexOf(order.status) < stages.indexOf(previous)))
  )
    return;
  active = order;
  if (Number.isFinite(serverNow)) {
    base = serverNow - order.created_at;
    observed = performance.now();
  } else observed = 0;
  if (visible) render();
  if (previous && previous !== order.status) {
    if (
      visible &&
      order.status === "DELIVERED" &&
      !document.documentElement.classList.contains("paused") &&
      !matchMedia("(prefers-reduced-motion: reduce)").matches
    )
      $("headline").classList.add("arrived");
    const label = stamp(order) + " · " + statuses[order.status];
    $("log").append(el("div", "statusLine", label));
    announce(label);
    if (!visible) notice(label);
  }
  if (terminal(order.status)) {
    controller?.abort();
    clearInterval(timer);
  }
}
async function cancel(order) {
  if (order.order_id !== currentId()) return;
  const buttons = document.querySelectorAll("#progress button");
  buttons.forEach((b) => (b.disabled = true));
  try {
    const cancelled = await api("cancel_order", { order_id: order.order_id });
    if (currentId() === order.order_id) update(cancelled);
  } catch (err) {
    error(err);
    if (currentId() === order.order_id) watch(order.order_id);
  } finally {
    buttons.forEach((b) => (b.disabled = false));
  }
}
function render() {
  const o = active,
    s = o.status,
    c = o.cart;
  const title = {
    PLACED: "Your order is placed!",
    ACCEPTED: "Your order was accepted!",
    PREPARING: "Your food is being prepared!",
    OUT_FOR_DELIVERY: "Your order is on the way!",
    DELIVERED: "Your order has arrived!",
    CANCELLED: "Your order was cancelled",
  };
  $("headline").textContent = title[s];
  $("reference").textContent = c.restaurant + " · Order " + stamp(o);
  pose(
    $("ask").firstElementChild,
    s === "CANCELLED"
      ? "error"
      : s === "DELIVERED" || s === "PLACED"
        ? "success"
        : "",
  );
  route ??= createRoute($("map"), "/static/assets/", c.restaurant);
  $("mapPanel").ariaLabel =
    "Simulated route from " +
    c.restaurant +
    " to delivery · " +
    stamp(o) +
    " · " +
    statuses[s];
  const position = stages.indexOf(s);
  clearInterval(timer);
  function tick() {
    const elapsed = observed
      ? base + (performance.now() - observed) / 1000
      : null;
    const remaining = elapsed === null ? null : Math.ceil(60 - elapsed);
    $("mapStatus").textContent =
      remaining > 0 && !terminal(s)
        ? "Demo · " + remaining + " s left"
        : statuses[s];
    const still =
      document.documentElement.classList.contains("paused") ||
      matchMedia("(prefers-reduced-motion:reduce)").matches;
    route.set(s, still || elapsed === null ? 0.5 : (elapsed - 45) / 15);
  }
  tick();
  if (!terminal(s)) timer = setInterval(tick, 1000);
  const list = el("ol", "timeline");
  list.ariaLabel = "Order progress for " + stamp(o);
  for (const [i, key] of (s === "CANCELLED"
    ? ["CANCELLED"]
    : stages
  ).entries()) {
    const li = el(
      "li",
      i < position ? "done" : key === s ? "now" : "future",
      el(
        "span",
        "",
        i < position || key === "DELIVERED"
          ? "✓"
          : key === "CANCELLED"
            ? "×"
            : "•",
      ),
      statuses[key],
    );
    if (key === s) li.setAttribute("aria-current", "step");
    list.append(li);
  }
  const refresh = btn("", () => watch(o.order_id), "refresh");
  refresh.textContent = "↻";
  refresh.ariaLabel = "Refresh status";
  const panel = $("progress");
  panel.replaceChildren(
    el("div", "between", el("h2", "", "Order progress"), refresh),
    list,
  );
  if (connection) panel.append(el("small", "", connection));
  for (const d of c.items)
    panel.append(
      el(
        "div",
        "trackItem",
        photo(d),
        el("strong", "", d.quantity + " × " + d.name),
        money(d.price * d.quantity),
      ),
    );
  panel.append(
    el("div", "between", el("b", "", "Total"), el("b", "", money(c.total))),
    el("p", "muted", o.address + " · Quoted " + c.eta_minutes + " min"),
    el("small", "", "Accelerated 60-second simulation · No live GPS"),
  );
  if (["PLACED", "ACCEPTED"].includes(s))
    panel.append(
      btn(
        "Cancel order",
        () =>
          confirmSheet(
            "Cancel " + stamp(o) + "?",
            c.restaurant +
              " · " +
              money(c.total) +
              " · " +
              c.items.map((d) => d.quantity + " × " + d.name).join(", "),
            "Confirm cancellation",
            () => cancel(o),
          ),
        "link",
      ),
    );
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) disconnect();
  else if (currentId()) watch(currentId());
});
