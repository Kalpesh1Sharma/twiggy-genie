def describe(d):
    allergens = ", ".join(d["allergens"]) or "none listed"
    diet = d["veg_type"] + (
        " · Jain" if d["jain_friendly"] and d["veg_type"] == "veg" else ""
    )
    return f"{d['name']} · ₹{d['price']} · {d['restaurant']} · {d['eta_minutes']} min · ★ {d['rating']} · spice {d['spice_level']}/5 · {diet} · allergens {allergens}"


def preview(a, hinglish):
    lines = [a["restaurant"]]
    for d in a["items"]:
        tags = ", ".join(d["allergens"]) or "none listed"
        diet = d["veg_type"] + (
            " · Jain" if d["jain_friendly"] and d["veg_type"] == "veg" else ""
        )
        lines.append(
            f"{d['quantity']} × {d['name']} at ₹{d['price']} each · {diet} · allergens {tags}"
        )
    lines.append(f"Total ₹{a['total']} · {a['eta_minutes']} min to {a['address']}.")
    if a["requires_second_confirmation"]:
        lines.append("Above ₹2,000, so I’ll ask twice.")
    lines.append(
        "Order kar doon? Reply yes or haan."
        if hinglish
        else "Place this order? Reply yes."
    )
    return "\n".join(lines)
