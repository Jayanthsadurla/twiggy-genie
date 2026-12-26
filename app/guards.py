"""Safety rules. Every path (REST, MCP, Genie) goes through these functions.

The AI cannot change them: they are plain code.
"""
import re
from datetime import datetime, timedelta, timezone

from . import config

IST = timezone(timedelta(hours=5, minutes=30))
ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")

DIETS = {
    "veg": lambda d: d.veg_type == "veg",
    "jain": lambda d: d.veg_type == "veg" and d.jain_friendly,
    "eggetarian": lambda d: d.veg_type in ("veg", "egg"),
    "nonveg": lambda d: True,
}
STRICTNESS = ["nonveg", "eggetarian", "veg", "jain"]

# Words a person may use for each allergen.
ALIASES = {
    "dairy": ["dairy", "milk", "lactose"],
    "gluten": ["gluten", "wheat"],
    "soy": ["soy", "soya"],
    "peanut": ["peanut", "peanuts", "groundnut", "groundnuts"],
    "tree_nut": ["tree nut", "tree nuts", "tree_nut", "cashew", "cashews", "almond", "almonds"],
    "egg": ["egg", "eggs"],
    "shellfish": ["shellfish", "prawn", "prawns", "shrimp", "crab"],
}


def normalise_allergens(values):
    out = set()
    for value in values or []:
        v = str(value).strip().lower()
        if v in ("nut", "nuts"):
            out |= {"peanut", "tree_nut"}
            continue
        match = next((a for a, words in ALIASES.items() if v == a or v in words), None)
        if match is None:
            raise ValueError(f"Unknown allergen '{value}'. Use one of: {', '.join(ALLERGENS)}")
        out.add(match)
    return sorted(out)


def read_limits(message: str) -> dict:
    """Pull hard limits out of a chat message, without asking the AI."""
    text = message.lower()
    found = set()
    words = {w: a for a, ws in ALIASES.items() for w in ws}
    words.update({"nut": "nuts", "nuts": "nuts"})
    any_word = "|".join(sorted(map(re.escape, words), key=len, reverse=True))
    one_list = rf"(?:{any_word})(?:\s*(?:,|and|or|&)\s*(?:{any_word}))*"
    patterns = [
        rf"(?:no|without|allergic to|allergy to|avoid)\s+({one_list})\b",
        rf"\b({one_list})[\s-]*(?:free|allergy)\b",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            for word in re.findall(rf"{any_word}", match.group(1)):
                found |= set(normalise_allergens([words[word]]))
    limits = {}
    if found:
        limits["allergens"] = sorted(found)
    if re.search(r"\bjain\b", text):
        limits["diet"] = "jain"
    elif re.search(r"(?<!non )(?<!non-)\b(vegetarian|i am veg|i'm veg|pure veg|veg food)\b", text):
        limits["diet"] = "veg"
    money = re.search(r"(?:under|below|within|less than|max)\s*(?:₹|rs\.?|inr)?\s*(\d{2,6})(?!\s*(?:min|km|\d))", text)
    if money:
        limits["max_total"] = int(money.group(1))
    minutes = re.search(r"(?:in|within|under)\s*(\d{1,3})\s*min", text)
    if minutes:
        limits["max_eta"] = int(minutes.group(1))
    return limits


def merge_limits(old: dict, new: dict) -> dict:
    """Combine chat limits. Allergies and diet only get stricter."""
    out = dict(old or {})
    if new.get("allergens"):
        out["allergens"] = sorted(set(out.get("allergens", [])) | set(new["allergens"]))
    if new.get("diet"):
        out["diet"] = max(out.get("diet", "nonveg"), new["diet"], key=STRICTNESS.index)
    for key in ("max_total", "max_eta"):  # money and time follow the latest request
        if key in new:
            out[key] = new[key]
    return out


def blocked_allergens(user) -> set:
    return set(user.allergens) | set((user.session or {}).get("allergens", []))


def effective_diet(user) -> str:
    return max(user.diet, (user.session or {}).get("diet", "nonveg"), key=STRICTNESS.index)


def is_open_now(restaurant, now=None) -> bool:
    if not restaurant.is_open:
        return False
    if not config.ENFORCE_HOURS:
        return True
    now = (now or datetime.now(IST)).strftime("%H:%M")
    start, end = restaurant.open_hours.split("-")
    if start <= end:
        return start <= now < end
    return now >= start or now < end  # hours that cross midnight, e.g. 18:00-02:00


def violations(user, dish, restaurant) -> list[str]:
    out = []
    clash = blocked_allergens(user) & set(dish.allergens)
    if clash:
        out.append("allergen: " + ", ".join(sorted(clash)))
    if not DIETS[effective_diet(user)](dish):
        out.append(f"diet: not {effective_diet(user)}")
    if not is_open_now(restaurant):
        out.append("restaurant is closed")
    if restaurant.city != user.city:
        out.append(f"restaurant is not in {user.city}")
    return out
