"""Create tables and load the dataset once."""
import json
from pathlib import Path

from . import auth
from .db import Base, Dish, Restaurant, Session, engine

DATA = Path(__file__).resolve().parent.parent / "data"


# Public demo accounts for reviewers. They hold no real data.
DEMO_PASSWORD = "TwiggyDemo123"
DEMO_USERS = [("veg@demo.twiggy", "veg", ["peanut"], "Bengaluru"),
              ("jain@demo.twiggy", "jain", ["gluten"], "Mumbai"),
              ("nonveg@demo.twiggy", "nonveg", [], "Hyderabad")]


def seed_demo_users():
    for email, diet, allergens, city in DEMO_USERS:
        try:
            auth.create_user(email, DEMO_PASSWORD, {"diet": diet, "allergens": allergens, "city": city})
        except ValueError:
            pass  # already there


def seed():
    Base.metadata.create_all(engine)
    with Session.begin() as db:
        if db.query(Restaurant).first():
            return
        db.add_all(Restaurant(**r) for r in json.loads((DATA / "restaurants.json").read_text("utf-8")))
        db.flush()
        db.add_all(Dish(**d) for d in json.loads((DATA / "dishes.json").read_text("utf-8")))


if __name__ == "__main__":
    seed()
    seed_demo_users()
    print("Database ready")
