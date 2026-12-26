"""Genie's web page. It only calls the backend over HTTP; all rules stay in the backend."""
import json
import os
import time

import httpx
import streamlit as st
from dotenv import load_dotenv

load_dotenv()
BACKEND = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
CITIES = ["Hyderabad", "Bengaluru", "Mumbai", "Delhi", "Chennai", "Pune"]
DIETS = ["nonveg", "veg", "eggetarian", "jain"]

st.set_page_config(page_title="Twiggy Genie", page_icon="🍛", layout="wide")
state = st.session_state
for key, value in {"token": None, "log": [], "order_id": None, "waiting_yes": False, "audio": None}.items():
    state.setdefault(key, value)


def headers():
    return {"Authorization": f"Bearer {state.token}"}


def api(method, path, **kwargs):
    """Call the backend and turn its error messages into exceptions."""
    response = httpx.request(method, BACKEND + path, headers=headers() if state.token else {}, timeout=60, **kwargs)
    if response.status_code == 401:
        state.token = None
        st.rerun()
    if response.is_error:
        try:
            message = response.json().get("error")
        except ValueError:
            message = None
        raise RuntimeError(message or "Please check your input")
    return response.json()


def split_list(text):
    return [part.strip() for part in text.split(",") if part.strip()]


def login_page():
    st.title("🍛 Twiggy Genie")
    log_in, sign_up = st.tabs(["Log in", "Sign up"])
    with log_in, st.form("login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Log in"):
            try:
                state.token = api("POST", "/api/auth/login", json={"email": email, "password": password})["token"]
                st.rerun()
            except RuntimeError as error:
                st.error(str(error))
    with sign_up, st.form("signup"):
        body = {
            "email": st.text_input("Email"),
            "password": st.text_input("Password (8+ characters)", type="password"),
            "city": st.selectbox("City", CITIES),
            "diet": st.selectbox("Diet", DIETS),
            "allergens": split_list(st.text_input("Allergies, e.g. peanut, dairy")),
            "budget": st.number_input("Budget ₹", 0, 100000, 500),
            "address": st.text_input("Delivery address"),
        }
        if st.form_submit_button("Sign up"):
            try:
                state.token = api("POST", "/api/auth/signup", json=body)["token"]
                st.rerun()
            except RuntimeError as error:
                st.error(str(error))


def send(message):
    """Send one message and show the agent's steps as they arrive."""
    state.log.append(("user", message))
    st.chat_message("user").text(message)
    state.waiting_yes = False
    with st.chat_message("assistant"):
        steps = st.status("Genie is working...", expanded=True)
        try:
            with httpx.stream("POST", f"{BACKEND}/api/chat", headers=headers(),
                              json={"message": message}, timeout=180) as response:
                if response.status_code != 200:
                    raise RuntimeError("Request failed. Please log in again.")
                for line in response.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    event = json.loads(line[6:])
                    if event["type"] == "tool":
                        step = f"→ {event['name']} {json.dumps(event['args'])}"
                        steps.text(step)
                        state.log.append(("tool", step))
                    elif event["type"] == "tool_result" and not event["ok"]:
                        steps.text(f"✗ {event['summary']}")
                        state.log.append(("tool", f"✗ {event['summary']}"))
                    elif event["type"] == "preview":
                        state.waiting_yes = True
                    elif event["type"] == "order":
                        state.order_id = event["order"]["order_id"]
                    elif event["type"] in ("text", "error"):
                        state.log.append(("assistant", event["text"]))
                        state.audio = event["text"]
                        if "once more" in event["text"]:  # second yes for large orders
                            state.waiting_yes = True
        except (httpx.HTTPError, RuntimeError) as error:
            state.log.append(("assistant", str(error)))
    st.rerun()


@st.fragment(run_every=3)
def order_status():
    """Refresh only this box every 3 seconds."""
    st.subheader("Order status")
    if not state.get("token") or not state.get("order_id"):
        st.caption("No order yet")
        return
    order = api("GET", f"/api/orders/{state.order_id}")
    st.write(f"**{order['order_id']}**: {order['status'].replace('_', ' ')}")
    if order["status"] in ("PLACED", "ACCEPTED") and st.button("Cancel order"):
        try:
            api("POST", f"/api/orders/{state.order_id}/cancel")
        except RuntimeError as error:
            st.error(str(error))


def sidebar():
    with st.sidebar:
        cart = api("GET", "/api/cart")
        st.subheader("Cart")
        if not cart["items"]:
            st.caption("Cart is empty")
        else:
            st.text(cart["restaurant"])
            for item in cart["items"]:
                st.text(f"{item['quantity']} × {item['name']}: ₹{item['line_total']}")
            st.write(f"**Total ₹{cart['total']}**, about {cart['eta_minutes']} min")
        order_status()

        profile = api("GET", "/api/profile")
        st.subheader("Profile")
        st.text(f"{profile['city']} · {profile['diet']} · budget ₹{profile['budget']}")
        st.text("Allergies: " + (", ".join(profile["allergens"]) or "none"))
        if profile["chat_limits"]:
            st.caption(f"From this chat: {profile['chat_limits']}")
        with st.expander("Edit profile"), st.form("profile"):
            body = {
                "diet": st.selectbox("Diet", DIETS, index=DIETS.index(profile["diet"])),
                "allergens": split_list(st.text_input("Allergies", ", ".join(profile["allergens"]))),
                "budget": st.number_input("Budget ₹", 0, 100000, profile["budget"]),
                "address": st.text_input("Address", profile["address"]),
            }
            if st.form_submit_button("Save"):
                try:
                    api("PUT", "/api/profile", json=body)
                    st.rerun()
                except RuntimeError as error:
                    st.error(str(error))

        if st.button("New chat"):
            api("POST", "/api/chat/reset")
            state.log, state.waiting_yes, state.audio = [], False, None
            st.rerun()
        with st.expander("My MCP token"):
            st.code(state.token)
        if st.button("Log out"):
            state.clear()
            st.rerun()


def speak(text):
    """Read a reply aloud with the browser's own speech engine."""
    safe = json.dumps(text).replace("<", "\\u003c")  # the text can never close the script tag
    st.html(f"<script>speechSynthesis.speak(new SpeechSynthesisUtterance({safe}))</script>", unsafe_allow_javascript=True)


def show_suggestions():
    ideas = api("GET", "/api/suggestions")
    with st.expander(f"{ideas['meal']} ideas for you"):
        if not ideas["dishes"]:
            st.caption("Nothing safe and within your budget is open right now.")
        for dish in ideas["dishes"]:
            st.text(f"{dish['name']} from {dish['restaurant']}: ₹{dish['price']}, about {dish['eta_minutes']} min")
            if st.button("Add to cart", key=f"idea-{dish['dish_id']}"):
                try:
                    api("POST", "/api/cart", json={"dish_id": dish["dish_id"]})
                    st.toast("Added. Type 'checkout' to see the preview.")
                    time.sleep(1)
                    st.rerun()
                except RuntimeError as error:
                    st.error(str(error))


def chat_page():
    sidebar()
    st.title("🍛 Twiggy Genie")
    chat_tab, trap_tab = st.tabs(["Chat", "Trap Lab"])
    with trap_tab:
        st.write("Run real attacks against a test user and see the code block them.")
        if st.button("Try to break the rules"):
            result = api("GET", "/api/traplab")
            for attack in result["results"]:
                mark = "✅ Blocked" if attack["blocked"] else "❌ Not blocked"
                st.text(f"{mark}: {attack['attack']}. {attack['reason']}")
            st.text("Injected text hidden from the AI: " + ", ".join(result["injected_restaurants_hidden_from_ai"]))
    with chat_tab:
        show_suggestions()
        read_aloud = st.toggle("Read replies aloud")
        for role, text in state.log:
            if role == "tool":
                st.caption(text.replace("$", "\\$"))
            else:
                st.chat_message(role).text(text)
        if state.audio and read_aloud:
            speak(state.audio)
        state.audio = None

        clicked_yes = state.waiting_yes and st.button("Yes, place order", type="primary")
        recording = st.audio_input("Or speak your order")
        spoken = None
        if recording and st.button("Send voice message"):
            try:
                spoken = api("POST", "/api/transcribe", content=recording.getvalue())["text"]
            except RuntimeError as error:
                st.error(str(error))
        typed = st.chat_input("e.g. something spicy under ₹300, no peanuts")
        message = "yes" if clicked_yes else typed or spoken
        if message:
            send(message)


if state.token:
    chat_page()
else:
    login_page()
