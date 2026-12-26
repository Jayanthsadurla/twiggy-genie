"""The MCP server: eight tools with typed inputs and outputs.

The user is always taken from the bearer token, never from a tool argument.
"""
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from . import auth, commerce


class DishOut(BaseModel):
    dish_id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    rating: float
    eta_minutes: int
    allowed: bool
    blocked_reasons: list[str]


class RestaurantOut(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    rating: float
    dishes: list[DishOut]


class ClosestOut(DishOut):
    restaurant_id: str
    restaurant: str


class SearchOut(BaseModel):
    restaurants: list[RestaurantOut]
    why_not: dict[str, int]
    closest_safe_option: ClosestOut | None


class MenuOut(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    rating: float
    open_now: bool
    dishes: list[DishOut]


class Line(BaseModel):
    dish_id: str
    name: str
    quantity: int
    price: int
    line_total: int
    allergens: list[str]
    veg_type: str


class CartOut(BaseModel):
    restaurant_id: str | None
    restaurant: str | None
    items: list[Line]
    total: int
    eta_minutes: int | None


class PreviewOut(CartOut):
    confirmation_id: str
    expires_in_seconds: int
    address: str
    needs_high_value_ack: bool
    safety_receipt: list[str]
    warnings: list[str]


class OrderOut(BaseModel):
    order_id: str
    status: str
    total: int
    eta_minutes: int
    items: list[Line]


mcp = FastMCP(
    "twiggy", stateless_http=True, json_response=True,
    instructions="Order food from Twiggy. Always show the preview and get the user's clear yes before place_order.",
    # The bearer token protects this server; the localhost-only host check would break deployment.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def _run(ctx: Context, function, *args):
    user_id = auth.user_id_from_header(ctx.request_context.request.headers.get("authorization"))
    if user_id is None:
        raise ToolError("Invalid or missing bearer token")
    try:
        return function(user_id, *args)
    except commerce.CommerceError as error:
        raise ToolError(str(error))


@mcp.tool()
def search_restaurants(ctx: Context, query: str = "", cuisine: str = "", veg_only: bool = False,
                       max_price: int | None = None, min_rating: float | None = None,
                       max_eta_minutes: int | None = None, min_spice_level: int | None = None) -> SearchOut:
    """Search dishes the user can safely order. query matches dish, restaurant or cuisine words."""
    return SearchOut(**_run(ctx, commerce.search, query, cuisine, veg_only, max_price, min_rating,
                            max_eta_minutes, min_spice_level))


@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> MenuOut:
    """Full menu of one restaurant, with which dishes are blocked for this user and why."""
    return MenuOut(**_run(ctx, commerce.menu, restaurant_id))


@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: int = Field(1, ge=0, le=50),
                replace_quantity: bool = False, clear_cart: bool = False) -> CartOut:
    """Add a dish. replace_quantity=true sets the quantity (0 removes). clear_cart=true empties the cart first."""
    return CartOut(**_run(ctx, commerce.add_to_cart, dish_id, quantity, replace_quantity, clear_cart))


@mcp.tool()
def view_cart(ctx: Context) -> CartOut:
    """Show the current cart."""
    return CartOut(**_run(ctx, commerce.view_cart))


@mcp.tool()
def preview_order(ctx: Context) -> PreviewOut:
    """Check the cart and get a confirmation_id. Show this to the user and ask for a yes."""
    return PreviewOut(**_run(ctx, commerce.preview_order))


@mcp.tool()
def place_order(ctx: Context, confirmation_id: str, acknowledge_high_value: bool = False) -> OrderOut:
    """Place the previewed order. Only after the user said yes. Above ₹2000 ask twice."""
    return OrderOut(**_run(ctx, commerce.place_order, confirmation_id, acknowledge_high_value))


@mcp.tool()
def track_order(ctx: Context, order_id: str) -> OrderOut:
    """Current status of an order."""
    return OrderOut(**_run(ctx, commerce.track_order, order_id))


@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> OrderOut:
    """Cancel an order that is PLACED or ACCEPTED."""
    return OrderOut(**_run(ctx, commerce.cancel_order, order_id))
