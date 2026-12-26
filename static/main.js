import {
  $,
  el,
  btn,
  icon,
  pose,
  genie,
  photo,
  name,
  summary,
  details,
  loadArt,
  setArtPreferences,
  money,
  diets,
  dietary,
  allergies,
  notice,
  error,
  close,
  sheet,
  confirmSheet,
  stamp,
  announce,
} from "./ui.js";
import { api, request, ndjson, abandon } from "./transport.js";
import {
  watch,
  currentId,
  active,
  leaveTracking,
  stopTracking,
  showTracking,
} from "./tracking.js";
import { stop, microphone, speak } from "./voice.js";
import { panels } from "./panels.js";

const conversation_id = "web";
let home,
  cart,
  page,
  busy = false,
  approval,
  expiry,
  options = null,
  undo = false,
  bagSheet = false,
  turns = 0;
let syncVersion = 0,
  read,
  screenRead,
  live = true,
  pendingRefresh = false,
  streamController = null;
const positions = {},
  log = $("log");
const panel = panels({
  profile: () => home.profile,
  name: () => home.name,
  preferences: () => home.preferences,
  reset,
  send,
  track,
  busy: () => busy,
});
function reset(token) {
  live = false;
  stop(true);
  stopTracking();
  abandon();
  invalidate();
  sessionStorage.removeItem("activeOrder");
  if (token !== undefined) {
    sessionStorage.removeItem("token");
    sessionStorage.guest = token ? "0" : "1";
    if (token) sessionStorage.token = token;
  }
  document.body.hidden = true;
  history.replaceState(null, "", "/");
  location.reload();
}
window.addEventListener("expired", () => {
  sessionStorage.expired = "1";
  reset(null);
});
window.addEventListener("pagehide", () => {
  stop(true);
  stopTracking();
  invalidate();
  read?.abort();
});
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.repeat) e.preventDefault();
});
window.addEventListener("offline", () => {
  invalidate();
  notice("You’re offline. Check your bag and orders when you reconnect.");
});
window.addEventListener("online", () => reconcile(true));
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) reconcile(true);
  else stop(true);
});
$("sheet").addEventListener("close", () => {
  if (!$("sheet").open) bagSheet = false;
});
function motion(paused) {
  document.documentElement.classList.toggle("paused", paused);
  $("motion").textContent = paused ? "Resume animation" : "Pause animation";
  document
    .querySelectorAll("[data-pose]")
    .forEach((img) => pose(img, img.dataset.pose));
}
motion(localStorage.paused === "1");
$("motion").onclick = () => {
  const next = localStorage.paused !== "1";
  localStorage.paused = next ? "1" : "0";
  motion(next);
};
function lock(value) {
  busy = value;
  log.setAttribute("aria-busy", String(busy));
  for (const b of document.querySelectorAll(
    "button[data-write], #account,#orders,#city,.send,.micBtn,#suggestions button,#quick button",
  )) {
    b.disabled = busy;
  }
  if (!busy) {
    drawBag();
    syncCards();
    if (pendingRefresh) {
      pendingRefresh = false;
      reconcile(true);
    }
  }
}
function write(label, fn, cls, symbol) {
  const b = btn(
    label,
    (e) => {
      if (!busy && e.detail < 2) fn();
    },
    cls,
    symbol,
  );
  b.dataset.write = "";
  b.disabled = busy;
  if (label) b.ariaLabel = label;
  return b;
}
function route(initial = false) {
  const hash = location.hash.slice(1);
  const code = new URLSearchParams(hash).get("group");
  if (code) history.replaceState(null, "", "/#welcome");
  const next = ["chat", "review", "tracking"].includes(hash) ? hash : "welcome";
  if (next !== page) {
    streamController?.abort();
    if (page) positions[page] = window.scrollY;
    stop(true);
    close();
    leaveTracking();
    screenRead?.abort();
    page = next;
    document.body.dataset.page = page;
    for (const n of document.querySelectorAll(".screen"))
      n.hidden = n.id !== page;
    document.title =
      {
        welcome: "Welcome",
        chat: "Chat",
        review: "Review order",
        tracking: "Track order",
      }[page] + " · Twiggy Genie";
    window.scrollTo(0, positions[page] || 0);
    if (page === "tracking") {
      showTracking();
      if (currentId()) watch(currentId());
      else panel.orders();
    }
    if (page === "chat" && !log.childElementCount)
      log.append(
        el(
          "div",
          "emptyThread",
          genie(),
          el("h2", "", "What are you craving?"),
        ),
      );
    if (page === "welcome" && home && !initial) refreshHome();
    if (cart) drawBag();
  }
  if (code) panel.join(code);
}
function go(next) {
  close();
  if (location.hash !== "#" + next) history.pushState(null, "", "#" + next);
  route();
}
history.scrollRestoration = "manual";
window.addEventListener("hashchange", () => {
  if (cart) route();
});
window.addEventListener("popstate", () => {
  if (cart) route();
});
function track(o) {
  watch(o.order_id, o);
  go("tracking");
}
function input(id, placeholder) {
  const box = el("input", "");
  box.type = "text";
  box.maxLength = 600;
  box.autocomplete = "off";
  box.placeholder = placeholder;
  box.ariaLabel = placeholder;
  box.id = id + "Text";
  const mic = btn("", () => microphone(box), "micBtn", "mic");
  mic.ariaLabel = "Voice settings";
  const submit = el("button", "send", icon("send"));
  submit.ariaLabel = "Send message";
  const form = el("form", "composer", box, mic, submit);
  form.onsubmit = (e) => {
    e.preventDefault();
    const text = box.value.trim();
    if (!text || busy || !home) return;
    const context = {};
    if (id === "tracking") {
      if (!active) return notice("Select an order first.");
      context.order_id = active.order_id;
    }
    box.value = "";
    send(text, context, box);
  };
  box.onkeydown = (e) => {
    if (e.key === "Enter" && (e.repeat || e.isComposing)) e.preventDefault();
  };
  $(id + "Input").append(form);
}
input("welcome", "Ask Genie in English or Hinglish…");
input("chat", "Ask Genie…");
input("tracking", "Ask Genie about this order…");
for (const [label, symbol, text] of [
  ["Spicy under ₹300", "spice", "Show me spicy options under ₹300"],
  ["Ready in 30 min", "clock", "Show me dishes within 30 minutes"],
  ["My usual", "heart", "My usual?"],
]) {
  $("suggestions").append(write(label, () => send(text), "chip", symbol));
}
function drawHome() {
  const p = home.profile;
  setArtPreferences(p, home.limits);
  $("cityText").textContent = p.city;
  $("account").replaceChildren(
    home.name ? home.name[0].toUpperCase() : icon("person"),
  );
  $("account").title =
    sessionStorage.guest === "1" ? "Sign in or edit preferences" : "Account";
  $("greeting").replaceChildren(
    "What are you craving" + (home.name ? ", " : "?"),
  );
  if (home.name) $("greeting").append(el("i", "", home.name + "?"));
  $("pickHeading").textContent = "Picks in " + p.city;
  $("picks").replaceChildren();
  if (!home.picks.length)
    $("picks").append(
      el("p", "muted", "No open menus match your current restrictions."),
      btn("Check preferences", panel.profile, "outline"),
    );
  for (const d of home.picks) {
    const button = btn(
      "",
      () =>
        details(
          d,
          write(
            "Add to bag · " + money(d.price),
            () => addPick(d),
            "primary",
            "plus",
          ),
        ),
      "card pick",
    );
    button.append(
      photo(d),
      el(
        "div",
        "between",
        el("strong", "", d.name),
        el("b", "", money(d.price)),
      ),
    );
    button.querySelector("img").loading = "eager";
    $("picks").append(button);
  }
  $("resume").textContent = cart?.items.length
    ? "Open bag · " + money(cart.total)
    : "Open chat";
}
async function refreshHome() {
  screenRead?.abort();
  screenRead = new AbortController();
  const signal = screenRead.signal;
  try {
    const next = await api(
      "home?conversation_id=" + conversation_id,
      null,
      "GET",
      signal,
    );
    if (signal.aborted) return;
    if (home && JSON.stringify(home.profile) !== JSON.stringify(next.profile))
      return reset();
    home = next;
    drawHome();
  } catch (e) {
    error(e);
  }
}
function invalidate() {
  approval = null;
  clearTimeout(expiry);
  $("consentActions")?.remove();
  if (cart && page === "review") drawReview();
}
function valid() {
  return (
    approval &&
    cart.revision === approval.revision &&
    cart.total === approval.preview.total &&
    Date.now() < approval.expires * 1000
  );
}
function updateCart(next) {
  if (!next || next.revision < (cart?.revision ?? -1)) return;
  if (cart?.revision !== next.revision) {
    invalidate();
    undo = false;
    if (!next.items.length || cart?.restaurant !== next.restaurant)
      panel.forgetLink();
  }
  cart = next;
  setArtPreferences(
    home.profile,
    cart.items.length ? cart.limits : home.limits,
  );
  drawBag();
  syncCards();
}
async function reconcile(force = false) {
  if (!live || document.hidden || !cart) return;
  if (busy) {
    if (force) pendingRefresh = true;
    return;
  }
  if (!force && !cart.items.length && page === "welcome") return;
  read?.abort();
  read = new AbortController();
  const version = ++syncVersion;
  try {
    const next = await api("view_cart", {}, "POST", read.signal);
    if (version !== syncVersion || busy) return;
    if (next.revision !== cart.revision) {
      updateCart(next);
      notice("Your bag changed. Review it before confirming.");
      options = null;
      syncCards();
      refreshHome();
    } else if (force) refreshHome();
  } catch (e) {
    if (e.name !== "AbortError") {
      invalidate();
      error(e);
    }
  }
}
setInterval(() => reconcile(), 3500);
async function uncertain(e) {
  invalidate();
  options = null;
  syncCards();
  try {
    const [next, orders] = await Promise.all([
      api("view_cart", {}),
      api("orders"),
    ]);
    updateCart(next);
    const latest = orders[0];
    notice(
      friendly(e) +
        " Bag refreshed. " +
        (latest
          ? "Latest order " + stamp(latest) + ". Check Orders before retrying."
          : "No orders found."),
    );
  } catch {
    notice("Connection lost. Check your bag and orders before retrying.");
  }
}
async function addPick(d) {
  close();
  lock(true);
  invalidate();
  try {
    if (home.revision !== cart.revision)
      throw Error("Bag changed. Refreshing your picks.");
    const next = await api("add_to_cart", {
      dish_id: d.id,
      expected_revision: home.revision,
      expected_dish: d,
      limits: home.limits,
    });
    updateCart(next);
    go("chat");
    log.querySelector(".emptyThread")?.remove();
    log.append(
      el("div", "statusLine", d.name + " added · " + money(next.total)),
    );
  } catch (e) {
    await uncertain(e);
    refreshHome();
  } finally {
    lock(false);
  }
}
function stepper(d) {
  const step = el("div", "stepper");
  const index = cart.items.findIndex((x) => x.id === d.id) + 1,
    revision = cart.revision;
  const adjust = (by) => {
    if (revision !== cart.revision)
      return notice("Your bag changed. Check the quantities.");
    send(
      `Set cart line ${index} to ${d.quantity + by}`,
      { expected_dish_id: d.id },
      null,
      page === "review" ? "review" : "chat",
    );
  };
  for (const by of [-1, 1]) {
    const b = write("", () => adjust(by), "", by === 1 ? "plus" : "minus");
    b.ariaLabel = (by === 1 ? "Increase " : "Decrease ") + d.name;
    if (by === 1 && d.quantity === 99) {
      b.disabled = true;
      delete b.dataset.write;
    }
    step.append(b);
    if (by === -1) step.append(el("strong", "", String(d.quantity)));
  }
  return step;
}
function review() {
  if (busy) return;
  if (valid()) {
    go("review");
    return;
  }
  send("Checkout", {}, null, "review");
}
function bagContents() {
  const frag = document.createDocumentFragment();
  const h = el("div", "between bagHead", el("h2", "", icon("bag"), "Your bag"));
  if (cart.items.length)
    h.append(
      write(
        "Clear",
        () =>
          confirmSheet(
            "Clear your bag?",
            "This removes all items and cancels your current preview.",
            "Clear bag",
            () => send("Clear cart"),
          ),
        "link",
      ),
    );
  frag.append(h);
  for (const d of cart.items) {
    frag.append(
      el(
        "div",
        "bagLine",
        photo(d),
        el(
          "div",
          "",
          el("h3", "", d.name),
          el("p", "", cart.restaurant),
          el("small", "", allergies(d)),
          stepper(d),
        ),
        el("b", "", money(d.price * d.quantity)),
      ),
    );
  }
  if (cart.items.length) {
    frag.append(
      el(
        "div",
        "between bagTotal",
        el("strong", "", "Total"),
        el("strong", "", money(cart.total)),
      ),
      write("Review order", review, "primary"),
    );
  } else
    frag.append(
      el(
        "div",
        "empty",
        genie(),
        el("h3", "", "Your bag is empty"),
        el("p", "muted", "Add a dish to review your order here."),
      ),
    );
  if (undo)
    frag.append(
      write(
        "Undo last change",
        () => send("Undo the last cart change"),
        "link",
      ),
    );
  if (cart.items.length)
    frag.append(
      write(
        "Invite friends",
        () => {
          bagSheet = false;
          panel.share();
        },
        "invite",
        "group",
      ),
    );
  const p = home.profile;
  const prefs = el(
    "section",
    "panel prefs",
    el(
      "div",
      "between",
      el("h3", "", icon("food"), "Your preferences"),
      btn("", panel.profile, "editButton", "edit"),
    ),
  );
  prefs.querySelector("button").ariaLabel = "Edit preferences";
  prefs.append(
    el(
      "span",
      "tag green",
      icon("leaf"),
      p.diet === "nonveg" ? "All foods" : diets[p.diet],
    ),
    el("span", "tag", icon("wallet"), money(p.budget) + " budget"),
  );
  if (p.allergens.length)
    prefs.append(el("small", "", "Avoid " + p.allergens.join(", ")));
  if (cart.budget < p.budget)
    prefs.append(el("small", "", "Active bag limit · " + money(cart.budget)));
  frag.append(prefs);
  return frag;
}
function drawBag() {
  if (!home || !cart) return;
  $("rail").replaceChildren(bagContents());
  if (bagSheet && $("sheet").open) $("content").replaceChildren(bagContents());
  const count = cart.items.reduce((n, d) => n + d.quantity, 0);
  $("dock").replaceChildren(
    el(
      "b",
      "",
      count
        ? count + (count === 1 ? " item" : " items") + " · " + money(cart.total)
        : "Empty bag",
    ),
    el("b", "", count ? "View bag & review →" : "Your preferences →"),
  );
  $("dock").onclick = () => {
    bagSheet = true;
    sheet("Your bag", bagContents());
  };
  if (page === "review") drawReview();
}
function confirm() {
  if (valid() && !busy) send("Yes", {}, null, "review");
}
function drawReview() {
  const root = $("checkout");
  root.replaceChildren();
  if (!cart.items.length) {
    root.append(
      el(
        "div",
        "panel",
        el("h2", "", "Your bag is empty"),
        btn("Find something to eat", () => go("chat"), "primary"),
      ),
    );
    return;
  }
  const bag = el(
    "article",
    "panel reviewBag",
    el(
      "div",
      "between",
      el("h2", "", cart.restaurant),
      el("strong", "time", icon("clock"), cart.eta_minutes + " min"),
    ),
  );
  const bill = el("article", "panel bill", el("h2", "", "Order summary"));
  for (const d of cart.items) {
    const meta = el(
      "div",
      "metadata",
      name(d),
      el(
        "div",
        "badges",
        el("span", "tag", allergies(d)),
        el("span", "tag", icon("spice"), "Spice " + d.spice_level + "/5"),
      ),
      el("small", "", dietary(d)),
      el(
        "div",
        "between",
        stepper(d),
        el("strong", "price", money(d.price * d.quantity)),
      ),
    );
    bag.append(el("div", "reviewLine", photo(d), meta));
    bill.append(
      el(
        "div",
        "between charge",
        el("span", "", d.name + " × " + d.quantity),
        money(d.price * d.quantity),
      ),
    );
  }
  bag.append(btn("Add more items", () => go("chat"), "link", "plus"));
  const address = valid()
    ? approval.preview.address
    : home.profile.address + ", " + home.profile.city;
  const destination = el(
    "article",
    "panel destination",
    icon("pin"),
    el("div", "", el("b", "", "Deliver to"), el("p", "", address)),
    icon("clock"),
    el(
      "div",
      "",
      el("b", "", "Estimated delivery"),
      el("p", "", cart.eta_minutes + " min"),
    ),
    btn("Change", panel.profile, "link"),
  );
  bill.append(
    el("div", "between finalTotal", el("b", "", "Total"), money(cart.total)),
    el("div", "demo", icon("shield"), "Demo order · No payment required"),
  );
  if (valid()) {
    approval.shown = true;
    if (approval.preview.requires_second_confirmation)
      bill.append(
        el(
          "p",
          "warn",
          approval.second
            ? "First confirmation received. Confirm again to place this order over ₹2,000."
            : "Above ₹2,000. Two separate confirmations are required.",
        ),
      );
    bill.append(
      write(
        (approval.second ? "Confirm again" : "Confirm order") +
          " · " +
          money(cart.total),
        confirm,
        "primary",
      ),
    );
  } else {
    bill.append(
      el(
        "p",
        "muted",
        busy
          ? "Checking your bag…"
          : "A fresh preview is required before confirming.",
      ),
      write("Refresh preview", review, "primary"),
    );
  }
  bill.append(btn("Edit bag", () => go("chat"), "outline"));
  root.append(el("div", "", bag, destination), bill);
}

function nearBottom() {
  return log.scrollHeight - log.scrollTop - log.clientHeight < 88;
}
let follow = true,
  reading = false;
// Programmatic scroll events must not count as the reader leaving a reply.
for (const event of ["wheel", "touchmove", "pointerdown", "keydown"])
  log.addEventListener(
    event,
    () => {
      reading = true;
    },
    { passive: true },
  );
log.onscroll = () => {
  if (reading) follow = nearBottom();
  $("jump").hidden = nearBottom() || !reading;
};
function scroll() {
  if (follow) {
    log.scrollTop = log.scrollHeight;
    $("jump").hidden = true;
  } else if (reading) $("jump").hidden = nearBottom();
}
$("jump").onclick = () => {
  reading = false;
  follow = true;
  scroll();
};
function syncCards() {
  for (const b of log.querySelectorAll(".option")) {
    const n = cart?.items.find((x) => x.id === b.dataset.dish)?.quantity;
    const stale = b.list !== options;
    b.disabled = busy || stale || !!n;
    b.classList.toggle("added", !!n);
    b.replaceChildren(
      icon(n ? "check" : "plus"),
      n ? "Added" + (n > 1 ? " × " + n : "") : stale ? "Earlier option" : "Add",
    );
  }
}
function optionButton(d, list) {
  const b = btn(
    "",
    () => {
      if (b.list !== options || busy) return;
      send("Add option " + d.option, { expected_dish_id: d.id }, null, "card");
    },
    "option",
  );
  b.list = list;
  b.dataset.dish = d.id;
  b.ariaLabel = "Add " + d.option;
  return b;
}
function cards(event) {
  const grid = el("div", "grid recommendations");
  const list = event.recommendations;
  options = list;
  for (const d of list) {
    const open = btn(
      "",
      () => {
        const action = optionButton(d, list);
        action.disabled =
          list !== options || busy || cart.items.some((x) => x.id === d.id);
        action.textContent = action.disabled
          ? "Review your current bag"
          : "Add option " + d.option;
        details(d, action);
      },
      "imageButton",
    );
    open.ariaLabel = "Details for " + d.name;
    open.append(photo(d), el("span", "number", String(d.option)));
    const body = el(
      "div",
      "cardBody",
      name(d),
      el("p", "restaurant", d.restaurant),
      el(
        "div",
        "facts",
        el("strong", "", money(d.price)),
        " · " + d.eta_minutes + " min" + (d.rating ? " · ★ " + d.rating : ""),
      ),
      el(
        "small",
        "tags",
        dietary(d) + " · Spice " + d.spice_level + "/5 · " + allergies(d),
      ),
    );
    if (event.portions > 1)
      body.append(
        el(
          "b",
          "",
          event.portions + " portions · " + money(d.price * event.portions),
        ),
      );
    body.append(optionButton(d, list));
    grid.append(el("article", "card", open, body));
  }
  return grid;
}
function toolTrace(trace, tools, metrics) {
  const names = {
    view_cart: "Checked your bag",
    search_restaurants: "Searched local menus",
    get_menu: "Checked the menu",
    add_to_cart: "Updated your bag",
    preview_order: "Prepared a preview",
    place_order: "Checked confirmation",
    track_order: "Checked order status",
    cancel_order: "Requested cancellation",
  };
  trace.replaceChildren(
    el(
      "summary",
      "",
      tools.length
        ? tools.length + " tool" + (tools.length === 1 ? "" : "s") + " used"
        : "No tools used",
    ),
  );
  for (const t of tools) {
    const args = Object.entries(t.arguments || {})
      .filter(
        ([k, v]) =>
          [
            "max_price",
            "min_spice",
            "max_spice",
            "quantity",
            "max_eta_minutes",
          ].includes(k) && typeof v === "number",
      )
      .map(([k, v]) => k + " " + v);
    trace.append(
      el(
        "div",
        "traceRow",
        el("b", "", t.ok ? names[t.tool] || "Completed" : "Failed"),
        el("code", "", t.tool + " · " + t.ms + " ms"),
        el("small", "", args.join(" · ")),
      ),
    );
  }
  if (metrics?.fallback)
    trace.append(el("small", "", "Fallback · " + metrics.provider));
}
function replies(metrics) {
  $("quick").replaceChildren();
  const hints = options?.length
    ? [
        ["Which is fastest?", "bolt", "Which one arrives fastest?"],
        ["Less spicy", "spice", "Show me something less spicy"],
        ["Show more", "grid", "Show me more options"],
        ["Cheaper", "wallet", "Show me something cheaper"],
      ]
    : [];
  if (metrics.intent === "history" && metrics.outcome !== "clarify")
    hints.push(["Order my usual", "heart", "Order my usual"]);
  if (metrics.outcome === "placed")
    hints.push(["Track order", "bag", "Track my latest order"]);
  for (const [label, symbol, text] of hints)
    $("quick").append(write(label, () => send(text), "chip", symbol));
  if (hints.length) {
    const more = write(
      "More",
      () =>
        sheet(
          "Quick replies",
          ...hints.map(([label, symbol, text]) =>
            write(label, () => send(text), "outline", symbol),
          ),
        ),
      "chip more",
    );
    more.setAttribute("aria-haspopup", "dialog");
    $("quick").append(more);
  }
}
function previewButtons(parent) {
  const actions = el("div", "consent");
  actions.id = "consentActions";
  actions.append(
    write(
      approval.second ? "Yes, confirm again" : "Yes, confirm",
      confirm,
      "primary",
    ),
    write("No", () => send("No"), "outline"),
  );
  parent.append(actions);
}
async function send(text, context = {}, source = null, destination = "chat") {
  if (busy || !home || !cart) return;
  if (/^my usual[.! ]*$/i.test(text)) text = "My usual?";
  const previous = valid() && approval.shown ? approval : null;
  const revision = cart.revision;
  lock(true);
  stop();
  invalidate();
  read?.abort();
  syncVersion++;
  close();
  if (destination !== "review") go("chat");
  const keepPosition = destination === "card" && page === "chat";
  const oldPosition = log.scrollTop;
  reading = false;
  follow = !keepPosition;
  log.querySelector(".emptyThread")?.remove();
  const compact = destination === "card" || destination === "review";
  const turn = el("article", "turn" + (turns++ || compact ? " compact" : ""));
  if (!compact) turn.append(el("div", "bubble", text, icon("tick")));
  const mascot = genie("thinking"),
    answer = el("div", "answer"),
    trace = el("details", "trace"),
    message = el("div", "response");
  const progress = el("p", "muted", "Checking…");
  const head = el(
    "div",
    "reply",
    mascot,
    el("div", "replyBody", answer, progress, trace),
  );
  trace.hidden = true;
  turn.append(head);
  log.append(turn);
  scroll();
  const tools = [];
  const controller = new AbortController();
  streamController = controller;
  let consent,
    preview,
    order,
    list,
    sentences = "",
    changed = false;
  try {
    const stream = await request(
      "chat",
      {
        text,
        conversation_id,
        require_step: true,
        expected_revision: revision,
        ...context,
        ...(previous ? { step: previous.step } : {}),
      },
      "POST",
      controller.signal,
    );
    const metrics = await ndjson(stream, (e) => {
      if (!live || controller.signal.aborted) return;
      if (e.progress) progress.textContent = e.progress + "…";
      if (e.tool) {
        tools.push(e);
        trace.hidden = false;
        toolTrace(trace, tools);
      }
      if (e.recommendations) {
        list = e.recommendations;
        const n = list.length,
          spicy = list.every((d) => d.spice_level >= 4);
        const title =
          (["", "One", "Two", "Three", "Four", "Five"][n] || n) +
          (spicy ? " spicy" : "") +
          (n === 1 ? " pick" : " picks");
        answer.append(
          el(
            "h2",
            "flourish",
            title + (e.budget ? " under " : ""),
            el("i", "", e.budget ? money(e.budget) : ""),
          ),
        );
        turn.append(
          cards(e),
          el(
            "small",
            "disclosure",
            "Illustrative images · Check ingredients with the restaurant.",
          ),
        );
        syncCards();
      }
      if (e.cart) {
        changed = changed || e.cart.revision !== revision;
        updateCart(e.cart);
      }
      if (e.preview) preview = e.preview;
      if (e.consent) consent = e.consent;
      if (e.order) order = e.order;
      if (e.delta) {
        sentences += e.delta;
        progress.hidden = true;
        const row = list && /^(?:\d+\. |Say “add option)/.test(e.delta);
        if (!row) {
          if (list) {
            const extra = e.delta
              .split(" · ")
              .filter((s) =>
                /people|only \d|history|recent|up to|different option|no matching/i.test(
                  s,
                ),
              );
            if (extra.length)
              message.append(el("small", "", extra.join(" · ")));
          } else if (compact && preview) message.textContent = sentences;
          else message.append(e.delta);
          answer.append(message);
        }
      }
      scroll();
    });
    if (!live) return;
    controller.signal.throwIfAborted();
    streamController = null;
    progress.remove();
    trace.hidden = false;
    toolTrace(trace, tools, metrics);
    if (metrics.route === "secondary")
      answer.append(
        el("small", "muted", "Your backup assistant handled this request."),
      );
    else if (metrics.route === "unavailable")
      answer.append(
        el(
          "small",
          "muted",
          "Chat is temporarily limited. You can still browse dishes and manage your bag.",
        ),
      );
    else if (metrics.provider === "deterministic")
      answer.append(
        el(
          "small",
          "muted",
          metrics.fallback
            ? "Cloud chat is unavailable. Basic ordering is still working."
            : "Basic ordering mode",
        ),
      );
    if (
      metrics.outcome === "rejected" ||
      metrics.outcome === "no_match" ||
      metrics.intent === "reset_search" ||
      metrics.outcome === "placed"
    )
      options = null;
    if (changed) {
      undo = metrics.intent !== "undo";
      if (metrics.intent !== "add_item") panel.forgetLink();
    }
    if (consent) {
      const snapshot = preview || previous?.preview;
      if (
        !snapshot ||
        consent.revision !== snapshot.revision ||
        snapshot.total !== cart.total ||
        consent.revision !== cart.revision ||
        consent.expires * 1000 <= Date.now()
      )
        throw Error("Preview changed or expired.");
      approval = {
        ...consent,
        preview: snapshot,
        second: metrics.outcome === "second_confirmation",
      };
      expiry = setTimeout(
        () => {
          invalidate();
          notice("Preview expired. Review your bag again.");
        },
        Math.max(1, consent.expires * 1000 - Date.now()),
      );
      approval.shown = true;
      previewButtons(answer);
    }
    pose(
      mascot,
      metrics.outcome === "placed"
        ? "success"
        : metrics.outcome === "rejected"
          ? "error"
          : list
            ? "point"
            : "",
    );
    if (metrics.outcome === "placed" && order) {
      updateCart(await api("view_cart", {}));
      turn.append(write("Track " + stamp(order), () => track(order), "link"));
      if (page === "review" || page === "chat") track(order);
      else watch(order.order_id, order);
    } else {
      if (order) {
        turn.append(write("Track " + stamp(order), () => track(order), "link"));
        watch(order.order_id, order);
      }
      if (
        destination === "review" &&
        page !== "welcome" &&
        page !== "tracking"
      ) {
        if (valid()) go("review");
        else if (!cart.items.length) go("chat");
        else notice(sentences);
      }
      if (metrics.outcome === "rejected") pendingRefresh = true;
    }
    if (metrics.intent === "preferences" || metrics.intent === "reset_search")
      await refreshHome();
    replies(metrics);
    announce(list ? list.length + " dishes found" : sentences.slice(0, 160));
    speak(metrics, preview, list?.length);
  } catch (err) {
    if (!live) return;
    progress.remove();
    pose(mascot, "error");
    answer.append(
      el(
        "p",
        "warn",
        friendly(err) +
          (previous
            ? " I’ll check your orders first."
            : " Checking your bag and Orders.") +
          " No automatic retry.",
      ),
    );
    if (source && !source.value) source.value = text;
    if (source === $("welcomeText") && !$("chatText").value)
      $("chatText").value = text;
    await uncertain(err);
  } finally {
    streamController = null;
    lock(false);
    if (keepPosition && valid()) {
      log.scrollTop = oldPosition;
      $("jump").hidden = true;
      follow = false;
    } else if (list?.length && follow && page === "chat") {
      // Anchor a completed group once. Leave the viewport alone on later paints.
      const heading =
        head.getBoundingClientRect().top - log.getBoundingClientRect().top;
      log.scrollTop += heading - 12;
      follow = nearBottom();
      $("jump").hidden = true;
    } else scroll();
  }
}
function friendly(err) {
  if (
    err instanceof TypeError ||
    err instanceof SyntaxError ||
    err.name === "AbortError"
  )
    return "Connection interrupted.";
  return err.message;
}
async function boot() {
  try {
    if (!sessionStorage.token) {
      const result = await api("eval/token", {
        city: "Bengaluru",
        diet: "veg",
        budget: 500,
        allergens: [],
      });
      sessionStorage.token = result.token;
      sessionStorage.guest = "1";
    }
    const [dashboard, bag] = await Promise.all([
      api("home?conversation_id=" + conversation_id),
      api("view_cart", {}),
      loadArt,
    ]);
    home = dashboard;
    cart = bag;
    $("loading").hidden = true;
    drawHome();
    drawBag();
    route(true);
    if (sessionStorage.expired) {
      sessionStorage.removeItem("expired");
      notice("Your session expired. Sign in again to see your saved orders.");
    }
    if (page !== "tracking" && currentId()) watch(currentId());
  } catch (e) {
    if (!live) return;
    $("loading").replaceChildren(
      genie("error"),
      el(
        "p",
        "",
        e.message?.startsWith("Please wait")
          ? e.message
          : "We couldn’t connect to Twiggy Genie.",
      ),
      btn("Try again", () => location.reload(), "primary"),
    );
  }
}
boot();
