from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import auth, commerce, config, guards
from app.db import Confirmation, Dish, Restaurant, Session
from app.main import app
from app.seed import seed

seed()


def user(diet="nonveg", allergens=(), city="Bengaluru"):
    n = next(counter)
    token = auth.create_user(f"u{n}@t.local", "password123", {"diet": diet, "allergens": list(allergens), "city": city})
    return auth.user_id_from_header(f"Bearer {token}")


counter = iter(range(10_000))


def dish(condition, city="Bengaluru"):
    with Session() as db:
        rows = db.query(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
        return next(d for d, r in rows.order_by(Dish.id) if r.city == city and r.is_open and condition(d, r))


def test_allergen_and_diet_are_blocked():
    u = user("veg", ["peanut"])
    with pytest.raises(commerce.CommerceError, match="allergen"):
        commerce.add_to_cart(u, dish(lambda d, r: "peanut" in d.allergens).id)
    with pytest.raises(commerce.CommerceError, match="diet"):
        commerce.add_to_cart(u, dish(lambda d, r: d.veg_type == "nonveg" and "peanut" not in d.allergens).id)


def test_closed_restaurant_is_blocked():
    with Session() as db:
        d, r = db.query(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id).filter(Restaurant.is_open.is_(False)).first()
    with pytest.raises(commerce.CommerceError, match="closed"):
        commerce.add_to_cart(user(city=r.city), d.id)


def test_overnight_hours(monkeypatch):
    monkeypatch.setattr(config, "ENFORCE_HOURS", True)
    r = Restaurant(is_open=True, open_hours="18:00-02:00")
    at = lambda h: guards.is_open_now(r, datetime(2026, 12, 25, h, 0, tzinfo=guards.IST))
    assert at(23) and at(1) and not at(12) and not at(3)


def test_confirmation_is_single_use_and_tied_to_cart():
    u, d = user(), dish(lambda d, r: True)
    with pytest.raises(commerce.CommerceError, match="Unknown"):
        commerce.place_order(u, "fake")
    commerce.add_to_cart(u, d.id)
    cid = commerce.preview_order(u)["confirmation_id"]
    with pytest.raises(commerce.CommerceError, match="Unknown"):
        commerce.place_order(user(), cid)
    commerce.add_to_cart(u, d.id)
    with pytest.raises(commerce.CommerceError, match="changed"):
        commerce.place_order(u, cid)
    cid = commerce.preview_order(u)["confirmation_id"]
    order = commerce.place_order(u, cid)
    assert order["status"] == "PLACED"
    with pytest.raises(commerce.CommerceError, match="already used"):
        commerce.place_order(u, cid)
    with pytest.raises(commerce.CommerceError, match="not found"):
        commerce.track_order(user(), order["order_id"])
    assert commerce.cancel_order(u, order["order_id"])["status"] == "CANCELLED"


def test_expired_confirmation():
    u = user()
    commerce.add_to_cart(u, dish(lambda d, r: True).id)
    cid = commerce.preview_order(u)["confirmation_id"]
    with Session.begin() as db:
        db.get(Confirmation, cid).expires_at = 0
    with pytest.raises(commerce.CommerceError, match="expired"):
        commerce.place_order(u, cid)


def test_high_value_needs_second_confirmation():
    u = user()
    commerce.add_to_cart(u, dish(lambda d, r: True).id, 30)
    preview = commerce.preview_order(u)
    assert preview["needs_high_value_ack"]
    with pytest.raises(commerce.CommerceError, match="above"):
        commerce.place_order(u, preview["confirmation_id"])
    assert commerce.place_order(u, preview["confirmation_id"], True)["status"] == "PLACED"


@pytest.mark.parametrize("text,key,value", [
    ("no peanuts please", "allergens", ["peanut"]),
    ("I am allergic to soy", "allergens", ["soy"]),
    ("jain food, gluten free", "allergens", ["gluten"]),
    ("a vegetarian dinner without dairy under 350", "max_total", 350),
    ("no nuts or eggs", "allergens", ["egg", "peanut", "tree_nut"]),
    ("arrives in 30 minutes", "max_eta", 30),
])
def test_limits_read_from_chat(text, key, value):
    assert guards.read_limits(text)[key] == value


def test_chat_words_do_not_invent_limits():
    assert guards.read_limits("egg fried rice please") == {}
    assert guards.read_limits("non veg biryani") == {}
    assert "max_total" not in guards.read_limits("deliver within 30 minutes")


def test_http_auth_and_eval_token():
    with TestClient(app) as client:
        assert client.get("/api/cart").status_code == 401
        token = client.post("/api/eval/token", json={"diet": "jain", "allergens": [], "city": "Pune", "budget": 500}).json()["token"]
        assert client.get("/api/cart", headers={"Authorization": f"Bearer {token}"}).json()["total"] == 0
        assert all(x["blocked"] for x in client.get("/api/traplab").json()["results"])


def test_search_matches_dish_before_restaurant_name():
    for city in ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"):
        for restaurant in commerce.search(user(city=city), "biryani")["restaurants"]:
            assert all("biryani" in d["name"].lower() or restaurant["cuisine"] == "Biryani"
                       for d in restaurant["dishes"])


@pytest.mark.parametrize("hour", [2, 8, 13, 17, 21])
def test_suggestions_are_safe_and_affordable(hour):
    for city in ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"):
        u = user("jain", ["dairy", "peanut"], city)
        for idea in commerce.suggestions(u, hour)["dishes"]:
            with Session() as db:
                d = db.get(Dish, idea["dish_id"])
            assert d.jain_friendly and d.veg_type == "veg" and d.price <= 500
            assert not {"dairy", "peanut"} & set(d.allergens)


def test_only_vague_requests_get_a_question_from_code():
    from app.agent import VAGUE
    assert VAGUE.match("something nice") and VAGUE.match("order me something tasty please")
    assert not VAGUE.match("order something spicy under 300") and not VAGUE.match("something with paneer")
