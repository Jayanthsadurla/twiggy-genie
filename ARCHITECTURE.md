# Architecture

```mermaid
flowchart LR
  U[User] --> W[Streamlit page]
  W -->|chat stream| A[Genie agent]
  A <--> L[LLM]
  A -->|MCP| M[MCP server /mcp]
  X[Claude, Cursor, Inspector] -->|MCP + bearer token| M
  W --> R[REST API]
  M --> C[Commerce service]
  R --> C
  C --> G[Guards]
  C --> D[(Postgres or SQLite)]
```

## Files
| File | Job |
| --- | --- |
| `app/guards.py` | Diet, allergen and opening-hour rules; reads limits from chat |
| `app/commerce.py` | Search, menu, cart, preview, orders, status simulator |
| `app/mcp_server.py` | Eight typed tools |
| `app/agent.py` | Chat loop and the "yes" gate |
| `app/auth.py` | Passwords (argon2) and hashed bearer tokens |
| `app/main.py` | REST routes, chat stream, voice, Trap Lab |
| `frontend/streamlit_app.py` | Web page: login, chat, cart, order status |

## Data model
- `users` 1—n `tokens`, `cart_items`, `confirmations`, `orders`
- `restaurants` 1—n `dishes`
- `users.session` holds extra limits said in chat
- `orders.items` is a copy of the lines at order time

## Why rules live in code
A model can be wrong or tricked. The guards run on add, on preview and again on place.
Restaurant descriptions are never returned by any tool, so injected text never reaches the model.
No tool can change the delivery address.

## Confirmation
`preview_order` stores a random id with the user, a hash of cart, prices and address, and a 10-minute expiry.
`place_order` checks all of these and marks the id used in a single update.
An id alone does not prove a human agreed, so Genie does not give the model `place_order`:
the code calls it only when the message right after a preview is a yes.
Outside clients rely on their own approval prompt for that step.

## Trade-offs
- Streamlit instead of React: all Python and quick to build, but two deployments and order status is refreshed, not pushed.
- Order status is computed from elapsed time: no background worker, survives restarts.
- Own agent loop instead of a framework: about 100 lines, easy to explain.
- Chat history in memory: simple, but limits the app to one instance.
- Search filters in Python: fine for 3,000 dishes, would move to SQL at larger scale.
