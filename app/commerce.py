"""The commerce service: search, menu, cart, preview, orders.

REST and MCP both call these functions, so the rules are the same everywhere.
Every function takes user_id from the login token, never from the request body.
"""
import hashlib
import json
import math
import secrets
import time
from datetime import datetime

from sqlalchemy import update

from . import config, guards
from .db import CartItem, Confirmation, Dish, Order, Restaurant, Session, User

STATUSES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


class CommerceError(Exception):
    """A rule was broken. The message is safe to show to the user."""


def distance_km(lat1, lng1, lat2, lng2):
    a = math.sin(math.radians(lat2 - lat1) / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(
        math.radians(lat2)) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def eta_minutes(user, restaurant, prep_minutes):
    return prep_minutes + math.ceil(distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng) * config.MINUTES_PER_KM)


def dish_view(user, dish, restaurant):
    problems = guards.violations(user, dish, restaurant)
    return {
        "dish_id": dish.id, "name": dish.name, "price": dish.price, "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly, "spice_level": dish.spice_level, "allergens": dish.allergens,
        "rating": dish.rating, "eta_minutes": eta_minutes(user, restaurant, dish.prep_minutes),
        "allowed": not problems, "blocked_reasons": problems,
    }


def _match_words(rows, query):
    """Match dish names first, then cuisine, then restaurant names.

    Order matters: a dessert shop called "Biryani Express" must not answer a search for biryani.
    """
    words = query.lower().split()
    if not words:
        return rows
    tiers = [lambda d, r: d.name, lambda d, r: f"{d.name} {r.cuisine}"]
    if len(words) > 1:  # one food word like "biryani" must not match a restaurant's name
        tiers.append(lambda d, r: f"{d.name} {r.cuisine} {r.name}")
    for text_of in tiers:
        found = [(d, r) for d, r in rows if all(w in text_of(d, r).lower() for w in words)]
        if found:
            return found
    return []


def search(user_id, query="", cuisine="", veg_only=False, max_price=None, min_rating=None,
           max_eta=None, min_spice=None, limit=8):
    """Find restaurants in the user's city with dishes this user can safely order."""
    with Session() as db:
        user = db.get(User, user_id)
        limits = user.session or {}
        max_eta = min(filter(None, [max_eta, limits.get("max_eta")]), default=None)
        max_price = min(filter(None, [max_price, limits.get("max_total")]), default=None)
        q = db.query(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
        rows = q.filter(Restaurant.city == user.city).all()

        if cuisine:
            rows = [(d, r) for d, r in rows if r.cuisine.lower() == cuisine.lower()]
        matches = _match_words(rows, query)  # before safety and number filters

        removed = {"not safe for your diet or allergies": 0, "closed": 0, "over price": 0,
                   "too slow": 0, "rating or spice filter": 0}
        found, safe_but_filtered = {}, []
        for dish, rest in matches:
            view = dish_view(user, dish, rest)
            if not view["allowed"]:
                closed = not guards.is_open_now(rest)
                removed["closed" if closed else "not safe for your diet or allergies"] += 1
                continue
            if veg_only and dish.veg_type != "veg":
                reason = "not safe for your diet or allergies"
            elif max_price is not None and dish.price > max_price:
                reason = "over price"
            elif max_eta is not None and view["eta_minutes"] > max_eta:
                reason = "too slow"
            elif (min_rating and rest.rating < min_rating) or (min_spice and dish.spice_level < min_spice):
                reason = "rating or spice filter"
            else:
                entry = found.setdefault(rest.id, {
                    "restaurant_id": rest.id, "name": rest.name, "cuisine": rest.cuisine,
                    "rating": rest.rating, "dishes": []})
                entry["dishes"].append(view)
                continue
            removed[reason] += 1
            safe_but_filtered.append({**view, "restaurant_id": rest.id, "restaurant": rest.name})

        results = sorted(found.values(), key=lambda r: -r["rating"])[:limit]
        for r in results:
            r["dishes"] = sorted(r["dishes"], key=lambda d: (-d["rating"], d["price"]))[:4]
        why_not, closest = {}, None
        if not results:
            why_not = {k: v for k, v in removed.items() if v}
            # Closest choice that is still safe: diet and allergies are never relaxed.
            if safe_but_filtered:
                closest = min(safe_but_filtered, key=lambda d: (d["price"], d["eta_minutes"]))
        return {"restaurants": results, "why_not": why_not, "closest_safe_option": closest}


def menu(user_id, restaurant_id):
    with Session() as db:
        user, rest = db.get(User, user_id), db.get(Restaurant, restaurant_id)
        if not rest:
            raise CommerceError("Restaurant not found")
        dishes = db.query(Dish).filter_by(restaurant_id=rest.id).order_by(Dish.id)
        return {"restaurant_id": rest.id, "name": rest.name, "cuisine": rest.cuisine,
                "rating": rest.rating, "open_now": guards.is_open_now(rest),
                "dishes": [dish_view(user, d, rest) for d in dishes]}


def _cart_rows(db, user_id):
    return (db.query(CartItem, Dish, Restaurant)
            .join(Dish, CartItem.dish_id == Dish.id)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .filter(CartItem.user_id == user_id).order_by(Dish.id).all())


def _cart_view(db, user):
    rows = _cart_rows(db, user.id)
    items = [{"dish_id": d.id, "name": d.name, "quantity": c.quantity, "price": d.price,
              "line_total": d.price * c.quantity, "allergens": d.allergens, "veg_type": d.veg_type}
             for c, d, _ in rows]
    rest = rows[0][2] if rows else None
    return {"restaurant_id": rest.id if rest else None, "restaurant": rest.name if rest else None,
            "items": items, "total": sum(i["line_total"] for i in items),
            "eta_minutes": max((eta_minutes(user, rest, d.prep_minutes) for _, d, _ in rows), default=None)}


def view_cart(user_id):
    with Session() as db:
        return _cart_view(db, db.get(User, user_id))


def add_to_cart(user_id, dish_id, quantity=1, replace_quantity=False, clear_cart=False):
    """Add a dish, or set its quantity (replace_quantity=True; 0 removes it)."""
    if quantity < 0 or quantity > 50 or (quantity == 0 and not replace_quantity):
        raise CommerceError("Quantity must be between 1 and 50")
    with Session.begin() as db:
        user, dish = db.get(User, user_id), db.get(Dish, dish_id)
        if not dish:
            raise CommerceError("Dish not found")
        item = db.get(CartItem, (user_id, dish_id))
        if quantity == 0:
            if item:
                db.delete(item)
        else:
            rest = db.get(Restaurant, dish.restaurant_id)
            problems = guards.violations(user, dish, rest)
            if problems:
                raise CommerceError(f"Cannot add {dish.name}: {'; '.join(problems)}")
            if clear_cart:
                db.query(CartItem).filter_by(user_id=user_id).delete()
                item = None
            elif any(r.id != rest.id for _, _, r in _cart_rows(db, user_id)):
                raise CommerceError("Your cart has items from another restaurant. "
                                    "Call again with clear_cart=true to replace them.")
            new_quantity = quantity if replace_quantity or not item else item.quantity + quantity
            if new_quantity > 50:
                raise CommerceError("Quantity must be between 1 and 50")
            if item:
                item.quantity = new_quantity
            else:
                db.add(CartItem(user_id=user_id, dish_id=dish_id, quantity=new_quantity))
        db.flush()
        return _cart_view(db, user)


def _cart_hash(user, cart):
    data = [[i["dish_id"], i["quantity"], i["price"]] for i in cart["items"]] + [user.address, user.lat, user.lng]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def _check_cart(db, user, cart):
    """Run every rule again on the whole cart."""
    if not cart["items"]:
        raise CommerceError("Your cart is empty")
    for _, dish, rest in _cart_rows(db, user.id):
        problems = guards.violations(user, dish, rest)
        if problems:
            raise CommerceError(f"Cannot order {dish.name}: {'; '.join(problems)}")
    limits = user.session or {}
    if limits.get("max_total") and cart["total"] > limits["max_total"]:
        raise CommerceError(f"Total ₹{cart['total']} is above the ₹{limits['max_total']} you asked for")
    if limits.get("max_eta") and cart["eta_minutes"] > limits["max_eta"]:
        raise CommerceError(f"Delivery takes {cart['eta_minutes']} min, over your {limits['max_eta']} min limit")


def preview_order(user_id):
    """Check the cart and hand out a short-lived confirmation id."""
    with Session.begin() as db:
        user = db.get(User, user_id)
        cart = _cart_view(db, user)
        _check_cart(db, user, cart)
        confirmation = Confirmation(id=secrets.token_urlsafe(16), user_id=user_id, total=cart["total"],
                                    cart_hash=_cart_hash(user, cart), used=False,
                                    expires_at=time.time() + config.CONFIRM_TTL_SECONDS)
        db.add(confirmation)
        blocked, diet = sorted(guards.blocked_allergens(user)), guards.effective_diet(user)
        receipt = [f"Diet checked: {diet}", f"Allergens blocked: {', '.join(blocked) or 'none set'}",
                   "Restaurant open and in your city", f"Estimated delivery: {cart['eta_minutes']} min"]
        warnings = []
        if user.budget and cart["total"] > user.budget:
            warnings.append(f"This is above your usual budget of ₹{user.budget}")
        high = cart["total"] > config.HIGH_VALUE_LIMIT
        if high:
            warnings.append(f"Total is above ₹{config.HIGH_VALUE_LIMIT}: a second confirmation is needed")
        return {**cart, "confirmation_id": confirmation.id, "expires_in_seconds": config.CONFIRM_TTL_SECONDS,
                "address": user.address or f"{user.city} (city centre)",
                "needs_high_value_ack": high, "safety_receipt": receipt, "warnings": warnings}


def place_order(user_id, confirmation_id, acknowledge_high_value=False):
    with Session.begin() as db:
        user = db.get(User, user_id)
        c = db.get(Confirmation, confirmation_id)
        if not c or c.user_id != user_id:
            raise CommerceError("Unknown confirmation id. Call preview_order first.")
        if c.used:
            raise CommerceError("This confirmation id was already used")
        if c.expires_at < time.time():
            raise CommerceError("Confirmation expired. Call preview_order again.")
        cart = _cart_view(db, user)
        if _cart_hash(user, cart) != c.cart_hash:
            raise CommerceError("Cart or address changed after the preview. Call preview_order again.")
        _check_cart(db, user, cart)
        if cart["total"] > config.HIGH_VALUE_LIMIT and not acknowledge_high_value:
            raise CommerceError(f"Total ₹{cart['total']} is above ₹{config.HIGH_VALUE_LIMIT}. Ask the user "
                                "again, then call with acknowledge_high_value=true.")
        # Mark as used in one statement, so two requests cannot both succeed.
        used = db.execute(update(Confirmation).where(Confirmation.id == c.id, Confirmation.used.is_(False))
                          .values(used=True))
        if used.rowcount != 1:
            raise CommerceError("This confirmation id was already used")
        order = Order(id="ORD-" + secrets.token_hex(5).upper(), user_id=user_id,
                      restaurant_id=cart["restaurant_id"], items=cart["items"], total=cart["total"],
                      address=user.address, eta_minutes=cart["eta_minutes"], created_at=time.time(),
                      cancelled=False)
        db.add(order)
        db.query(CartItem).filter_by(user_id=user_id).delete()
        return _order_view(order)


def _status(order):
    """Order simulator: the status moves forward as time passes."""
    if order.cancelled:
        return "CANCELLED"
    step = int((time.time() - order.created_at) // config.SIM_STEP_SECONDS)
    return STATUSES[min(step, len(STATUSES) - 1)]


def _order_view(order):
    return {"order_id": order.id, "status": _status(order), "total": order.total,
            "eta_minutes": order.eta_minutes, "items": order.items}


def _own_order(db, user_id, order_id):
    order = db.get(Order, order_id)
    if not order or order.user_id != user_id:
        raise CommerceError("Order not found")
    return order


def track_order(user_id, order_id):
    with Session() as db:
        return _order_view(_own_order(db, user_id, order_id))


def cancel_order(user_id, order_id):
    with Session.begin() as db:
        order = _own_order(db, user_id, order_id)
        if _status(order) not in ("PLACED", "ACCEPTED"):
            raise CommerceError(f"Too late to cancel: the order is {_status(order)}")
        order.cancelled = True
        return _order_view(order)


# Which dishes suit which time of day (hours in IST).
MEALS = [(6, 11, "Breakfast", ["dosa", "idli", "upma", "paratha", "vada"]),
         (11, 16, "Lunch", ["biryani", "rice", "dal", "chole", "bowl"]),
         (16, 19, "Snacks", ["puri", "pav", "roll", "vada", "dabeli"]),
         (19, 23, "Dinner", ["biryani", "paneer", "dal", "chicken", "khichdi"])]


def suggestions(user_id, hour=None):
    """Up to 3 safe, affordable dishes for this time of day. No AI involved."""
    hour = datetime.now(guards.IST).hour if hour is None else hour
    meal, words = next(((m, w) for start, end, m, w in MEALS if start <= hour < end),
                       ("Late night", ["roll", "brownie", "biryani", "custard"]))
    with Session() as db:
        budget = db.get(User, user_id).budget
    picks = []
    for word in words:  # search() already applies diet, allergies, city and opening hours
        found = search(user_id, word, max_price=budget or None)["restaurants"]
        if found:
            dish = found[0]["dishes"][0]
            picks.append({"dish_id": dish["dish_id"], "name": dish["name"], "price": dish["price"],
                          "restaurant": found[0]["name"], "eta_minutes": dish["eta_minutes"]})
        if len(picks) == 3:
            break
    return {"meal": meal, "dishes": picks}


def past_orders(user_id, limit=3):
    with Session() as db:
        orders = db.query(Order).filter_by(user_id=user_id, cancelled=False).order_by(Order.created_at.desc())
        return [{"restaurant_id": o.restaurant_id, "restaurant": db.get(Restaurant, o.restaurant_id).name,
                 "items": [{"dish_id": i["dish_id"], "name": i["name"], "quantity": i["quantity"]} for i in o.items]}
                for o in orders.limit(limit)]
