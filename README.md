# Twiggy Genie

Order food from any AI assistant over MCP, or from Twiggy's own chat.

A FastAPI app serves the commerce API, the MCP server (`/mcp`) and the agent. A Streamlit app is the Genie web page.

Design and trade-offs: [ARCHITECTURE.md](ARCHITECTURE.md). Model used: `gemini-3.5-flash-lite`.

Live links:

- Frontend: https://twiggy-genie-frontend-ua5q.onrender.com
- Backend: https://twiggy-genie-bd35.onrender.com
- API Documentation: https://twiggy-genie-bd35.onrender.com/docs
- Health Check: https://twiggy-genie-bd35.onrender.com/health
- MCP Endpoint: https://twiggy-genie-bd35.onrender.com/mcp
- GitHub: https://github.com/Jayanthsadurla/twiggy-genie

## Run it

```bash
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # fill in the three LLM_ values (below)
uvicorn app.main:app --port 8000

# in a second terminal
streamlit run frontend/streamlit_app.py
```

For Gemini, set these in `.env`:

```
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
LLM_API_KEY=your-key
LLM_MODEL=gemini-3.5-flash-lite
```

Open http://localhost:8501. The database is created and seeded on first start.

If you use another port, also set `PORT`, because Genie calls its own MCP server.

## Deploy

1. **Backend (Render):** build `pip install -r requirements.txt`, start `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Set the variables from `.env.example`. Run one instance with one worker (chat history is kept in memory).

   Backend: https://twiggy-genie-bd35.onrender.com

2. **Frontend (Render):** build `pip install -r requirements.txt`. Set the environment variable `BACKEND_URL` to `https://twiggy-genie-bd35.onrender.com`.

   Start command:
   `streamlit run frontend/streamlit_app.py --server.address 0.0.0.0 --server.port $PORT`

   Frontend: https://twiggy-genie-frontend-ua5q.onrender.com

The frontend address is the live application link. MCP clients use the Render backend address.

## Test logins

Password for all: `TwiggyDemo123`

- `veg@demo.twiggy`: veg, peanut allergy, Bengaluru
- `jain@demo.twiggy`: Jain, gluten allergy, Mumbai
- `nonveg@demo.twiggy`: non-veg, Hyderabad

## Get an MCP token

```bash
curl -X POST https://twiggy-genie-bd35.onrender.com/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

MCP URL: `https://twiggy-genie-bd35.onrender.com/mcp`, header `Authorization: Bearer <token>`.

Try it with `npx @modelcontextprotocol/inspector` (transport: Streamable HTTP).

Cursor `mcp.json`:

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-genie-bd35.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer <token>"
      }
    }
  }
}
```

## Rules and choices

- ETA = dish prep minutes + 3 minutes per km (about 20 km/h), from the city centre unless `lat`/`lng` are set on the profile.
- Orders only in the user's city, during opening hours in IST.
- Budget in the profile gives a warning. A limit said in chat ("under 300") blocks the order.
- Above ₹2,000: Genie asks twice; `place_order` needs `acknowledge_high_value=true`.

## Tests and evals

```bash
pytest -q
python evals/run.py --url http://127.0.0.1:8000 --limit 40
```

### Eval results

Run on 27 Dec 2026 against the live backend with `gemini-3.5-flash-lite` (`--limit 30`). Raw results: `evals/results.json`.

| Measure | Result |
| --- | --- |
| Intents run | 30 |
| Task success | 96.7% (29 of 30) |
| Constraint violations | 0 |
| Runs with errors | 0 |
| Average tool calls | 3.07 |
| Average latency | 8.06 s |
| Tokens | 222,161 in, 2,316 out |
| Estimated cost at paid prices | about $0.07 ($0.30 / $2.50 per 1M tokens) |

The sample file repeats some request texts, so 30 runs are fewer than 30 different requests. The pass check is automatic and lenient: it reads the cart and preview, but does not judge how good the reply is.

**One failure and the change.** Intent 4, "something nice", failed: instead of asking a question, Genie picked a dish (Paneer Butter Masala) and showed a preview. Nothing was ordered. The model was left to decide. I added a check in `app/agent.py` so that clearly vague requests get one question from code, with a test. The numbers above are from before this change.

## Feature status

| Item | Status |
| --- | --- |
| M1 auth and profile | Done |
| M2 commerce API | Done |
| M3 MCP server | Done; tested with the official MCP Python client, and on the live link (token, 8 tools, search) |
| M4 Genie agent | Done; order flow tried with Gemini |
| M5 guardrails | Done, with tests |
| M6 evals | Done: 30 runs, results above |
| G1 streaming and tool trace | Tool calls stream live; the final reply arrives in one piece |
| G2 past-order memory | Basic: last 3 orders are given to the model; untested with a real model |
| G3 live tracking | Backend pushes server-sent events; the Streamlit page checks every 3 seconds |
| Voice, Hinglish | Voice input works with Gemini; replies read by the browser. Hinglish not yet tested |
| Safety receipt, "why not", Trap Lab | Done |
| Time-of-day suggestions | Done, with tests |
| Group orders, weather suggestions | Not done |

## Known limits

- Chat history is lost when the server restarts.
- No rate limit on login or on the open test-token endpoint.
- Chat limits are read by simple English patterns; the profile is the reliable place for allergies.
- The voice recorder sometimes shows an error on the live app; refreshing or typing the order works.

## AI usage log

- 25-27 Dec 2026, Claude: planning, first version of the code, tests and documents, debugging help, removing duplicate routes, updating the eval script and README.
- Me: set up the project locally, ran the tests, added the Gemini key, tested login, ordering and voice, pushed to GitHub, deployed on Render, checked the MCP endpoint on the live link.
