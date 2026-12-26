import {
  $,
  el,
  btn,
  field,
  sheet,
  close,
  notice,
  error,
  genie,
  photo,
  diets,
  money,
  stamp,
  statuses,
  confirmSheet,
  summary,
} from "./ui.js";
import { api } from "./transport.js";
const cities = ["Bengaluru", "Pune", "Mumbai", "Hyderabad", "Delhi", "Chennai"];
const defaultProfile = {
  city: "Bengaluru",
  diet: "veg",
  allergens: [],
  budget: 500,
  address: "City centre",
};
const known = [
  "peanut",
  "tree_nut",
  "dairy",
  "egg",
  "shellfish",
  "soy",
  "gluten",
  "fish",
];
export function panels(app) {
  let read, invite;
  function fresh() {
    read?.abort();
    read = new AbortController();
    return read.signal;
  }
  $("sheet").addEventListener("close", () => {
    if (!$("sheet").open) read?.abort();
  });
  async function submit(task) {
    if (app.busy() || $("sheet").dataset.working) return;
    $("problem").textContent = "";
    $("sheet").dataset.working = "1";
    $("content").inert = true;
    $("close").disabled = true;
    try {
      await task();
    } catch (e) {
      error(e);
    } finally {
      delete $("sheet").dataset.working;
      $("content").inert = false;
      $("close").disabled = false;
    }
  }
  $("sheet").oncancel = (e) => {
    if ($("sheet").dataset.working) e.preventDefault();
  };
  function profileFields(p) {
    const city = field(
      "Delivery city",
      "",
      p.city,
      Object.fromEntries(cities.map((c) => [c, c])),
    );
    const diet = field("Diet", "", p.diet, {
      veg: "Vegetarian",
      eggetarian: "Eggetarian",
      jain: "Jain",
      nonveg: "All foods",
    });
    const budget = field("Total budget (₹)", "number", p.budget);
    Object.assign(budget.input, { required: true, min: 1, max: 100000 });
    const address = field("Delivery address", "text", p.address);
    Object.assign(address.input, { required: true, maxLength: 180 });
    const tags = el(
      "fieldset",
      "checks",
      el("legend", "", "Exclude allergens"),
    );
    for (const key of known) {
      const input = el("input", "");
      input.type = "checkbox";
      input.value = key;
      input.checked = p.allergens.includes(key);
      tags.append(el("label", "", input, key.replace("_", " ")));
    }
    const lat = field("Latitude", "number", p.lat ?? ""),
      lng = field("Longitude", "number", p.lng ?? "");
    for (const f of [lat, lng]) {
      f.input.step = "any";
      f.input.min = f === lat ? -90 : -180;
      f.input.max = f === lat ? 90 : 180;
    }
    city.input.onchange = () => {
      lat.input.value = lng.input.value = "";
    };
    return {
      nodes: [
        city.node,
        address.node,
        el("div", "pair", diet.node, budget.node),
        tags,
        el(
          "details",
          "",
          el("summary", "", "Optional delivery coordinates"),
          el("div", "pair", lat.node, lng.node),
        ),
      ],
      value: () => ({
        city: city.input.value,
        address: address.input.value.trim(),
        diet: diet.input.value,
        budget: Number(budget.input.value),
        lat: lat.input.value ? Number(lat.input.value) : null,
        lng: lng.input.value ? Number(lng.input.value) : null,
        allergens: [...tags.querySelectorAll(":checked")].map((n) => n.value),
      }),
    };
  }
  function profile() {
    const fields = profileFields(app.profile());
    const form = el(
      "form",
      "",
      ...fields.nodes,
      el(
        "p",
        "warn",
        "Saving clears the current bag, shared links, preview and chat context.",
      ),
      el("button", "primary", "Save and reset bag"),
    );
    form.onsubmit = (e) => {
      e.preventDefault();
      submit(async () => {
        await api("profile", fields.value(), "PUT");
        app.reset();
      });
    };
    sheet("Delivery & preferences", form);
  }
  function auth(signup) {
    const email = field("Email", "email"),
      password = field("Password · 10+ characters", "password"),
      name = field("Display name (optional)");
    email.input.required = password.input.required = true;
    password.input.minLength = 10;
    password.input.autocomplete = signup ? "new-password" : "current-password";
    name.input.maxLength = 36;
    const fields = profileFields(defaultProfile);
    const form = el("form", "", email.node, password.node);
    if (signup) form.append(name.node, ...fields.nodes);
    form.append(el("button", "primary", signup ? "Create account" : "Sign in"));
    form.onsubmit = (e) => {
      e.preventDefault();
      submit(async () => {
        const data = {
          email: email.input.value.trim(),
          password: password.input.value,
        };
        if (signup)
          Object.assign(data, {
            display_name: name.input.value,
            profile: fields.value(),
          });
        const result = await api(signup ? "signup" : "login", data);
        app.reset(result.token);
      });
    };
    sheet(
      signup ? "Create an account" : "Sign in",
      el("p", "muted", "Your guest bag and history stay separate."),
      form,
      btn(
        signup ? "Sign in instead" : "Create an account",
        () => auth(!signup),
        "link",
      ),
    );
  }
  function account() {
    const p = app.profile(),
      guest = sessionStorage.guest === "1";
    const choices = field(
      "Food preference",
      "",
      "mild",
      Object.fromEntries(
        [
          "mild",
          "spicy",
          "south indian",
          "north indian",
          "chinese",
          "healthy",
          "street food",
        ].map((v) => [v, v]),
      ),
    );
    sheet(
      guest ? "Guest account" : app.name() || "Your account",
      el(
        "p",
        "",
        p.city +
          " · " +
          (p.diet === "nonveg" ? "All foods" : diets[p.diet]) +
          " · " +
          money(p.budget),
      ),
      btn("Delivery & preferences", profile, "outline", "edit"),
      btn("Previous orders", orders, "outline", "bag"),
      el("h3", "", "Saved tastes"),
      el(
        "p",
        "muted",
        app.preferences().join(", ") || "No saved preferences yet.",
      ),
      choices.node,
      btn(
        "Remember preference",
        () => app.send("Remember I prefer " + choices.input.value + " food"),
        "outline",
      ),
      btn(
        "Show learned preferences",
        () => app.send("Show my saved preferences"),
        "link",
      ),
      btn(
        "Forget saved food preferences",
        () =>
          confirmSheet(
            "Forget food preferences?",
            "Earlier orders will no longer guide recommendations. Your receipts and profile stay intact.",
            "Forget preferences",
            () => app.send("Forget my saved food preferences"),
          ),
        "link",
      ),
      btn(
        "Reset temporary filters",
        () => app.send("Start a fresh search"),
        "link",
      ),
      btn(
        $("motion").textContent,
        () => {
          $("motion").click();
          account();
        },
        "outline",
      ),
      guest
        ? btn("Sign in", () => auth(false), "primary")
        : btn(
            "Log out",
            () =>
              submit(async () => {
                await api("logout", {});
                app.reset(null);
              }),
            "outline",
          ),
    );
    if (guest)
      $("content").append(
        btn("Create an account", () => auth(true), "outline"),
      );
  }
  async function orders() {
    sheet("Orders", el("p", "", "Looking up orders…"));
    const signal = fresh();
    try {
      const list = await api("orders", null, "GET", signal);
      if (signal.aborted) return;
      $("content").replaceChildren();
      if (!list.length)
        $("content").append(
          genie(),
          el("p", "", "No orders on this account yet."),
        );
      for (const o of list) {
        const c = o.cart,
          box = el(
            "article",
            "orderRow",
            el("div", "between", el("h3", "", c.restaurant), money(c.total)),
            el(
              "small",
              "",
              stamp(o) +
                " · " +
                statuses[o.status] +
                " · " +
                new Date(o.created_at * 1000).toLocaleDateString("en-IN"),
            ),
            ...c.items.map((d) =>
              el(
                "div",
                "historyLine",
                photo(d),
                el(
                  "div",
                  "",
                  d.quantity + " × " + d.name,
                  el("small", "", summary(d)),
                ),
              ),
            ),
          );
        const row = el(
          "div",
          "pair",
          btn("Track order", () => app.track(o), "outline"),
        );
        if (o.status !== "CANCELLED")
          row.append(
            btn(
              "Reorder",
              () => app.send("Reorder this order", { order_id: o.order_id }),
              "primary",
            ),
          );
        box.append(row);
        $("content").append(box);
      }
    } catch (e) {
      error(e);
    }
  }
  function share() {
    if (!invite || invite.expires * 1000 <= Date.now()) return create();
    const f = field(
      "Private contribution link",
      "text",
      location.origin + "/#group=" + invite.code,
    );
    f.input.readOnly = true;
    f.input.id = "shareUrl";
    f.input.onclick = () => f.input.select();
    const copy = btn(
      "Copy link",
      async () => {
        f.input.select();
        try {
          await navigator.clipboard.writeText(f.input.value);
          copy.textContent = "Copied";
        } catch {
          $("problem").textContent = "Copy the selected link manually.";
        }
      },
      "primary",
    );
    sheet(
      "Invite friends",
      el(
        "p",
        "",
        "Friends in your city can add one eligible item at a time. Only you can check out.",
      ),
      f.node,
      el(
        "small",
        "",
        "Expires at " + new Date(invite.expires * 1000).toLocaleTimeString(),
      ),
      copy,
      btn("Reissue link", create, "outline"),
      btn(
        "Revoke link",
        () =>
          submit(async () => {
            await api("revoke", {});
            invite = null;
            close();
            notice("Link revoked");
          }),
        "link",
      ),
    );
    if (navigator.share)
      $("content").append(
        btn(
          "Share link",
          () =>
            navigator
              .share({ url: f.input.value })
              .catch(() => f.input.select()),
          "outline",
        ),
      );
  }
  function create() {
    sheet("Invite friends", el("p", "", "Creating your group link…"));
    submit(async () => {
      invite = await api("invite", {});
      share();
    });
  }
  async function join(code, added = false) {
    sheet("Join a group bag", el("p", "", "Checking this invitation…"));
    const signal = fresh();
    try {
      const group = await api("group", { code }, "POST", signal);
      if (signal.aborted) return;
      const menu = el("div", "");
      menu.id = "menu";
      sheet(
        group.restaurant,
        el(
          "p",
          "",
          group.city +
            " · Add one item to your friend’s bag. The host checks out.",
        ),
        menu,
      );
      if (added) menu.append(el("p", "success", "Added to host bag"));
      if (!group.items.length)
        menu.append(
          el("p", "", "No more items fit the current budget and restrictions."),
        );
      for (const d of group.items)
        menu.append(
          el(
            "div",
            "contribution",
            photo(d),
            el(
              "div",
              "",
              el("strong", "", d.name),
              el("small", "", summary(d)),
              btn(
                "Add · " + money(d.price),
                () =>
                  submit(async () => {
                    try {
                      await api("group", { code, dish_id: d.id });
                      await join(code, true);
                    } catch (e) {
                      menu.replaceChildren(
                        el(
                          "p",
                          "warn",
                          "Check with the host before trying again.",
                        ),
                      );
                      throw e;
                    }
                  }),
                "outline",
                "plus",
              ),
            ),
          ),
        );
    } catch (e) {
      if (!signal.aborted) {
        $("content").replaceChildren(
          el(
            "p",
            "",
            "Ask the host for a new link or check your delivery city.",
          ),
        );
        error(e);
      }
    }
  }
  $("city").onclick = profile;
  $("account").onclick = account;
  $("orders").onclick = orders;
  return {
    profile,
    orders,
    account,
    share,
    join,
    forgetLink: () => (invite = null),
  };
}
