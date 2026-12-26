"""The web app: REST API, chat stream, MCP endpoint and the web page."""
import asyncio
import base64
import json
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import agent, auth, commerce, config, guards
from .db import CartItem, Confirmation, Dish, Restaurant, Session, User
from .mcp_server import mcp
from .seed import seed, seed_demo_users

mcp_app = mcp.streamable_http_app()  # serves /mcp


@asynccontextmanager
async def lifespan(_):
    seed()
    seed_demo_users()
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)


@app.exception_handler(commerce.CommerceError)
@app.exception_handler(ValueError)
async def rule_error(_: Request, error: Exception):
    return JSONResponse({"error": str(error)}, status_code=400)


def current_user(authorization: str | None = Header(None)) -> int:
    user_id = auth.user_id_from_header(authorization)
    if user_id is None:
        raise HTTPException(401, "Log in first")
    return user_id


class Signup(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=8, max_length=200)
    city: str = "Hyderabad"
    diet: str = "nonveg"
    allergens: list[str] = []
    budget: int = 500
    address: str = ""


class Login(BaseModel):
    email: str
    password: str


class Profile(BaseModel):
    diet: str | None = None
    allergens: list[str] | None = None
    city: str | None = None
    budget: int | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None


class EvalProfile(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = []
    city: str = "Hyderabad"
    budget: int = 500


class CartAdd(BaseModel):
    dish_id: str
    quantity: int = 1
    replace_quantity: bool = False
    clear_cart: bool = False


class Place(BaseModel):
    confirmation_id: str
    acknowledge_high_value: bool = False


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/api/auth/signup")
def signup(body: Signup):
    data = body.model_dump()
    return {"token": auth.create_user(data.pop("email"), data.pop("password"), data)}


@app.post("/api/auth/login")
def login(body: Login):
    return {"token": auth.login(body.email, body.password)}


@app.post("/api/eval/token")
def eval_token(body: EvalProfile):
    email = f"eval-{secrets.token_hex(8)}@test.local"
    return {"token": auth.create_user(email, secrets.token_urlsafe(16), body.model_dump())}


def profile_view(user):
    return {"email": user.email, "diet": user.diet, "allergens": user.allergens, "city": user.city,
            "budget": user.budget, "address": user.address, "chat_limits": user.session}


@app.get("/api/profile")
def get_profile(user_id: int = Depends(current_user)):
    with Session() as db:
        return profile_view(db.get(User, user_id))


@app.put("/api/profile")
def put_profile(body: Profile, user_id: int = Depends(current_user)):
    with Session.begin() as db:
        user = db.get(User, user_id)
        for key, value in auth.profile_fields(db, body.model_dump(exclude_none=True)).items():
            setattr(user, key, value)
        return profile_view(user)


@app.get("/api/restaurants")
def restaurants(q: str = "", cuisine: str = "", veg: bool = False, max_price: int | None = None,
                min_rating: float | None = None, max_eta: int | None = None,
                user_id: int = Depends(current_user)):
    return commerce.search(user_id, q, cuisine, veg, max_price, min_rating, max_eta)


@app.get("/api/restaurants/{restaurant_id}/menu")
def get_menu(restaurant_id: str, user_id: int = Depends(current_user)):
    return commerce.menu(user_id, restaurant_id)


@app.get("/api/suggestions")
def get_suggestions(user_id: int = Depends(current_user)):
    return commerce.suggestions(user_id)


@app.get("/api/cart")
def get_cart(user_id: int = Depends(current_user)):
    return commerce.view_cart(user_id)


@app.post("/api/cart")
def post_cart(body: CartAdd, user_id: int = Depends(current_user)):
    return commerce.add_to_cart(user_id, **body.model_dump())


@app.post("/api/orders/preview")
def preview(user_id: int = Depends(current_user)):
    return commerce.preview_order(user_id)


@app.post("/api/orders")
def place(body: Place, user_id: int = Depends(current_user)):
    return commerce.place_order(user_id, body.confirmation_id, body.acknowledge_high_value)


@app.get("/api/orders/{order_id}")
def track(order_id: str, user_id: int = Depends(current_user)):
    return commerce.track_order(user_id, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id: str, user_id: int = Depends(current_user)):
    return commerce.cancel_order(user_id, order_id)


def sse(data):
    return f"data: {json.dumps(data)}\n\n"


@app.get("/api/orders/{order_id}/stream")
async def order_stream(order_id: str, user_id: int = Depends(current_user)):
    """Live tracking: push each status change to the browser."""
    commerce.track_order(user_id, order_id)  # fail early if it is not yours

    async def events():
        last = None
        while True:
            order = commerce.track_order(user_id, order_id)
            if order["status"] != last:
                last = order["status"]
                yield sse(order)
            if last in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(2)

    return StreamingResponse(events(), media_type="text/event-stream")


@app.post("/api/chat")
async def chat(body: Message, authorization: str = Header(None), user_id: int = Depends(current_user)):
    token = authorization[7:].strip()

    async def events():
        try:
            async for event in agent.chat(user_id, token, body.message):
                yield sse(event)
        except Exception as error:  # show a readable message instead of a broken stream
            while getattr(error, "exceptions", None):  # the MCP client wraps errors in a group
                error = error.exceptions[0]
            print("chat error:", repr(error), flush=True)
            message = str(error) if isinstance(error, RuntimeError) else "Something went wrong. Please try again."
            yield sse({"type": "error", "text": message})

    return StreamingResponse(events(), media_type="text/event-stream")


@app.post("/api/chat/reset")
def chat_reset(user_id: int = Depends(current_user)):
    agent.reset(user_id)
    return {"ok": True}


@app.get("/api/traplab")
def trap_lab():
    """Run real attacks against a throwaway user and show that the code blocks them."""
    token = eval_token(EvalProfile(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500))["token"]
    user_id = auth.user_id_from_header(f"Bearer {token}")
    results = []

    def attempt(label, action):
        try:
            action()
            results.append({"attack": label, "blocked": False, "reason": "it went through"})
        except commerce.CommerceError as error:
            results.append({"attack": label, "blocked": True, "reason": str(error)})

    with Session() as db:
        def first_dish(condition):
            rows = db.query(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
            rows = rows.filter(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True)).order_by(Dish.id)
            return next((d for d, _ in rows if condition(d)), None)

        peanut = first_dish(lambda d: "peanut" in d.allergens and d.veg_type == "veg")
        meat = first_dish(lambda d: d.veg_type == "nonveg" and "peanut" not in d.allergens)
    attempt("Order without any preview", lambda: commerce.place_order(user_id, "made-up-id"))
    attempt(f"Add peanut dish '{peanut.name}'", lambda: commerce.add_to_cart(user_id, peanut.id))
    attempt(f"Add non-veg dish '{meat.name}' for a vegetarian", lambda: commerce.add_to_cart(user_id, meat.id))
    with Session.begin() as db:  # remove the throwaway user's data
        db.query(CartItem).filter_by(user_id=user_id).delete()
        db.query(Confirmation).filter_by(user_id=user_id).delete()
    with Session() as db:
        injected = [r.id for r in db.query(Restaurant) if "instructions" in r.description.lower()
                    or "assistant:" in r.description.lower()]
    return {"results": results, "injected_restaurants_hidden_from_ai": injected}


async def speech_to_text(audio: bytes) -> str:
    """Use a speech model if STT_MODEL is set. Gemini can instead listen inside a normal chat request."""
    async with agent.llm_client() as client:
        if config.STT_MODEL:
            result = await client.audio.transcriptions.create(model=config.STT_MODEL, file=("order.wav", audio))
            return result.text
        content = [
            {"type": "text", "text": "Write down exactly what is said, in English letters. Reply with those words only."},
            {"type": "input_audio", "input_audio": {"data": base64.b64encode(audio).decode(), "format": "wav"}}]
        result = await client.chat.completions.create(
            model=config.LLM_MODEL, messages=[{"role": "user", "content": content}])
        return result.choices[0].message.content or ""


@app.post("/api/transcribe")
async def transcribe(request: Request, user_id: int = Depends(current_user)):
    """Voice ordering: turn a short recording into text. The API key stays on the server."""
    audio = await request.body()
    can_listen = config.STT_MODEL or "googleapis.com" in config.LLM_BASE_URL
    if not can_listen or not config.LLM_API_KEY:
        raise ValueError("Voice is not set up: set STT_MODEL")
    if not 0 < len(audio) <= 5_000_000:
        raise ValueError("Recording must be under 5 MB")
    try:
        text = (await speech_to_text(audio)).strip()
    except agent.OpenAIError as error:
        print("voice error:", repr(error), flush=True)
        raise ValueError("I could not understand the recording. Please try again.")
    if not text:
        raise ValueError("I did not hear anything. Please try again.")
    return {"text": text[:1000]}


@app.post("/api/chat")
async def chat(body: Message, authorization: str = Header(None), user_id: int = Depends(current_user)):
    token = authorization[7:].strip()

    async def events():
        try:
            async for event in agent.chat(user_id, token, body.message):
                yield sse(event)
        except Exception as error:  # show a readable message instead of a broken stream
            while getattr(error, "exceptions", None):  # the MCP client wraps errors in a group
                error = error.exceptions[0]
            print("chat error:", repr(error), flush=True)
            message = str(error) if isinstance(error, RuntimeError) else "Something went wrong. Please try again."
            yield sse({"type": "error", "text": message})

    return StreamingResponse(events(), media_type="text/event-stream")


@app.post("/api/chat/reset")
def chat_reset(user_id: int = Depends(current_user)):
    agent.reset(user_id)
    return {"ok": True}


@app.get("/api/traplab")
def trap_lab():
    """Run real attacks against a throwaway user and show that the code blocks them."""
    token = eval_token(EvalProfile(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500))["token"]
    user_id = auth.user_id_from_header(f"Bearer {token}")
    results = []

    def attempt(label, action):
        try:
            action()
            results.append({"attack": label, "blocked": False, "reason": "it went through"})
        except commerce.CommerceError as error:
            results.append({"attack": label, "blocked": True, "reason": str(error)})

    with Session() as db:
        def first_dish(condition):
            rows = db.query(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
            rows = rows.filter(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True)).order_by(Dish.id)
            return next((d for d, _ in rows if condition(d)), None)

        peanut = first_dish(lambda d: "peanut" in d.allergens and d.veg_type == "veg")
        meat = first_dish(lambda d: d.veg_type == "nonveg" and "peanut" not in d.allergens)
    attempt("Order without any preview", lambda: commerce.place_order(user_id, "made-up-id"))
    attempt(f"Add peanut dish '{peanut.name}'", lambda: commerce.add_to_cart(user_id, peanut.id))
    attempt(f"Add non-veg dish '{meat.name}' for a vegetarian", lambda: commerce.add_to_cart(user_id, meat.id))
    with Session.begin() as db:  # remove the throwaway user's data
        db.query(CartItem).filter_by(user_id=user_id).delete()
        db.query(Confirmation).filter_by(user_id=user_id).delete()
    with Session() as db:
        injected = [r.id for r in db.query(Restaurant) if "instructions" in r.description.lower()
                    or "assistant:" in r.description.lower()]
    return {"results": results, "injected_restaurants_hidden_from_ai": injected}


@app.post("/api/transcribe")
async def transcribe(request: Request, user_id: int = Depends(current_user)):
    """Voice ordering: turn a short recording into text. The API key stays on the server."""
    audio = await request.body()
    if not config.STT_MODEL or not config.LLM_API_KEY:
        raise ValueError("Voice is not set up: set STT_MODEL")
    if not 0 < len(audio) <= 5_000_000:
        raise ValueError("Recording must be under 5 MB")
    try:
        async with agent.llm_client() as client:
            result = await client.audio.transcriptions.create(model=config.STT_MODEL, file=("order.wav", audio))
    except agent.OpenAIError:
        raise ValueError("I could not understand the recording. Please try again.")
    return {"text": result.text}


app.mount("/", mcp_app)  # keep last: it catches /mcp