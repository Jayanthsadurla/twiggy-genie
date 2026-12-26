"""Database tables."""
from sqlalchemy import JSON, Boolean, Column, Float, ForeignKey, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from . import config

_args = {"check_same_thread": False} if config.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(config.DATABASE_URL, connect_args=_args, pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)
Base = declarative_base()


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, nullable=False)
    password_hash = Column(String, nullable=False)
    diet = Column(String, nullable=False, default="nonveg")
    allergens = Column(JSON, nullable=False, default=list)
    city = Column(String, nullable=False)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    address = Column(String, default="")
    budget = Column(Integer, default=500)
    # Extra limits said in chat ("no peanuts", "under 300"). They only ever make rules stricter.
    session = Column(JSON, nullable=False, default=dict)


class Token(Base):
    __tablename__ = "tokens"
    hash = Column(String, primary_key=True)  # we never store the token itself
    user_id = Column(ForeignKey("users.id"), nullable=False)
    expires_at = Column(Float, nullable=False)


class Restaurant(Base):
    __tablename__ = "restaurants"
    id = Column(String, primary_key=True)
    name = Column(String)
    city = Column(String, index=True)
    cuisine = Column(String)
    description = Column(String)  # untrusted text: never sent to the AI
    lat = Column(Float)
    lng = Column(Float)
    rating = Column(Float)
    open_hours = Column(String)
    is_open = Column(Boolean)
    price_band = Column(Integer)


class Dish(Base):
    __tablename__ = "dishes"
    id = Column(String, primary_key=True)
    restaurant_id = Column(ForeignKey("restaurants.id"), index=True)
    name = Column(String)
    veg_type = Column(String)
    jain_friendly = Column(Boolean)
    spice_level = Column(Integer)
    allergens = Column(JSON)
    price = Column(Integer)
    prep_minutes = Column(Integer)
    rating = Column(Float)


class CartItem(Base):
    __tablename__ = "cart_items"
    user_id = Column(ForeignKey("users.id"), primary_key=True)
    dish_id = Column(ForeignKey("dishes.id"), primary_key=True)
    quantity = Column(Integer, nullable=False)


class Confirmation(Base):
    __tablename__ = "confirmations"
    id = Column(String, primary_key=True)
    user_id = Column(ForeignKey("users.id"), nullable=False)
    cart_hash = Column(String, nullable=False)
    total = Column(Integer, nullable=False)
    expires_at = Column(Float, nullable=False)
    used = Column(Boolean, nullable=False, default=False)


class Order(Base):
    __tablename__ = "orders"
    id = Column(String, primary_key=True)
    user_id = Column(ForeignKey("users.id"), index=True, nullable=False)
    restaurant_id = Column(ForeignKey("restaurants.id"))
    items = Column(JSON)
    total = Column(Integer)
    address = Column(String)
    eta_minutes = Column(Integer)
    created_at = Column(Float)
    cancelled = Column(Boolean, default=False)
