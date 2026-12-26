"""Sign up, log in and bearer tokens."""
import hashlib
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from . import guards
from .db import Restaurant, Session, Token, User

hasher = PasswordHasher()


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def city_centre(db, city: str):
    rows = db.query(Restaurant).filter(Restaurant.city.ilike(city.strip())).all()
    if not rows:
        cities = sorted({r.city for r in db.query(Restaurant)})
        raise ValueError(f"We deliver only in: {', '.join(cities)}")
    return rows[0].city, sum(r.lat for r in rows) / len(rows), sum(r.lng for r in rows) / len(rows)


def profile_fields(db, data: dict) -> dict:
    """Check profile input and turn it into column values."""
    out = {}
    if "diet" in data:
        if data["diet"] not in guards.DIETS:
            raise ValueError("diet must be veg, jain, eggetarian or nonveg")
        out["diet"] = data["diet"]
    if "allergens" in data:
        out["allergens"] = guards.normalise_allergens(data["allergens"])
    if "city" in data:
        out["city"], out["lat"], out["lng"] = city_centre(db, data["city"])
    if "budget" in data:
        out["budget"] = max(0, int(data["budget"]))
    if "address" in data:
        out["address"] = str(data["address"])[:300]
    for key, low, high in (("lat", -90, 90), ("lng", -180, 180)):
        if data.get(key) is not None:
            if not low <= float(data[key]) <= high:
                raise ValueError(f"{key} is out of range")
            out[key] = float(data[key])
    return out


def issue_token(db, user_id: int, days: int = 7) -> str:
    token = secrets.token_urlsafe(32)
    db.add(Token(hash=_digest(token), user_id=user_id, expires_at=time.time() + days * 86400))
    return token


def create_user(email: str, password: str, profile: dict) -> str:
    with Session.begin() as db:
        email = email.strip().lower()
        if db.query(User).filter_by(email=email).first():
            raise ValueError("That email is already registered")
        fields = {"address": "", **profile}
        fields.setdefault("city", "Hyderabad")
        user = User(email=email, password_hash=hasher.hash(password), **profile_fields(db, fields))
        db.add(user)
        db.flush()
        return issue_token(db, user.id)


def login(email: str, password: str) -> str:
    with Session.begin() as db:
        user = db.query(User).filter_by(email=email.strip().lower()).first()
        try:
            if user:
                hasher.verify(user.password_hash, password)
                return issue_token(db, user.id)
        except VerifyMismatchError:
            pass
    raise ValueError("Wrong email or password")


def user_id_from_header(header: str | None) -> int | None:
    if not header or not header.lower().startswith("bearer "):
        return None
    with Session() as db:
        row = db.get(Token, _digest(header[7:].strip()))
        return row.user_id if row and row.expires_at > time.time() else None
