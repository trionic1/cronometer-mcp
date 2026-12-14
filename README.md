<p align="center">
  <img src="assets/logo.svg" alt="cronometer-mcp logo" width="96" height="96" />
</p>

<h1 align="center">cronometer-mcp</h1>

<p align="center">
  Self-hosted MCP server for Cronometer. Tell Claude, ChatGPT, Gemini, or any MCP-compatible AI what you ate and let it log the food, macros, and goal updates directly to your diary.
</p>

## Why this exists

Tired of manually searching and logging foods yourself? Simply save it in your notepad, speak it out into a chat (or type it), and let the billion dollar AI supercenters do the math for you. Pull out your phone, open the AI assistant you already use, and say things like:

* *"Log four rice cakes and 10 grams of honey into Cronometer."*
* *"Log 200 grams of chicken, 30 grams of zero sugar barbecue sauce, and 100 grams of cooked rice."*
* *"Bump my protein target to 180g and set calories to 2200."*

Instead of just printing a rough macro estimate in chat, the AI searches Cronometer, resolves the foods and gram weights, logs them straight to your diary, and reads back your updated totals. Cronometer does not offer an official public API, so this project bridges your AI app directly to Cronometer's mobile endpoints.

## You have to self-host this

There is **no hosted public server** for this project. Your Cronometer login stays on your own hardware.

* **To use this from your phone:** You need this server running on a PC or always-on home machine, exposed over HTTPS with something like **Tailscale Funnel** (`tailscale funnel 8787`) or a **Cloudflare Tunnel** so your mobile AI app can reach it.
* **To use this on your desktop only:** Desktop MCP clients (Claude Desktop, Claude Code, Codex, Cursor) can launch `server.py` locally over `stdio` without opening any ports or tunnels.

<p align="center">
  <img src="assets/gemini-connector.png" alt="Gemini Custom Connected App showing synced Cronometer MCP tools" width="680" />
</p>

## What's supported

* **Food search and lookup:** Search Cronometer's database (`find_food`), inspect full macro/micronutrient profiles and serving measures (`get_food`), and pull your 20 most recently logged foods plus custom foods, recipes, and saved meals (`get_recent_and_custom_foods`).
* **Meal and single-item logging:** Log individual foods by gram weight or named measure (`log_food`), or batch-log a multi-item meal in one call (`log_meal`) with itemized macros, meal totals, and updated daily totals.
* **Editing and deleting entries:** Update the gram weight, measure, or meal group of an existing diary entry (`edit_diary_entry`) or delete entries (`remove_diary_entries`).
* **Diary notes and daily summaries:** Add text notes (`add_diary_note`) and read consumed vs. target calories, macros, burned kcal, and remaining allowance (`get_daily_summary`).
* **Calorie, macro, and nutrient goals:** Read all current targets (`get_nutrition_targets`), update calorie and macro goals in one call (`update_macro_goals`), or update any specific nutrient target by name or ID (`update_nutrition_target`).
* **Remote mobile access:** Built-in Streamable HTTP transport (`/mcp`), standard OAuth 2.0 + PKCE + Dynamic Client Registration (`/.well-known/*`, `/oauth/*`), brute-force lockout on authorization, and persistent local session/token caching so restarts do not drop your connection or trigger Cronometer login rate limits.

## What's not supported

* Creating new custom foods, recipes, or meals from scratch
* Logging exercises, biometrics (weight, blood pressure), or fasting timers
* Barcode scanning or photo/voice uploads directly to Cronometer
* Interactive 2FA/TOTP prompts during login (only standard email + password accounts are handled)
* Official Cronometer OAuth or public API support (this uses undocumented mobile endpoints)

## Unknown or not yet tested

* **Live write verification:** `edit_diary_entry`, `add_diary_note`, `remove_diary_entries`, `add_serving`, and `update_macro_goals` / `update_nutrition_target` were verified against live Cronometer endpoints for command acceptance and required JSON fields, but full live write-and-readback cycles against a user account have not been run in an automated test suite yet.
* **Live read endpoints verified:** `login`, `find_food`, `get_recent_foods`, `get_myfoods`, `get_diary`, `get_nutrients`, and `GET /api/v3/user/{id}/targets` were tested live against a real account.
* **Cross-platform scripts:** The `.bat` launcher scripts are Windows-only. On Linux or macOS, run `server.py` directly with Python.

## Installation

### Prerequisites

* Python 3.11 or newer
* A Cronometer account with an email and password (if you normally use Google Sign-In, set a password in your Cronometer account settings first)
* Optional, for phone access outside your LAN: [Tailscale](https://tailscale.com/download) (Funnel) or Cloudflare Tunnel

### Windows (one-click `.bat` setup)

1. Clone or download the repository, then double-click `setup.bat`.
   * It creates `.venv`, installs `requirements.txt`, copies `.env.example` to `.env`, generates `MCP_BEARER_TOKEN`, and opens `.env` in Notepad.
2. Fill in `CRONOMETER_EMAIL`, `CRONOMETER_PASSWORD`, and `CRONOMETER_TZ` (for example `America/Chicago`) in `.env`. Leave `CRONOMETER_AUTH_TOKEN` blank. Save and close Notepad.
3. Double-click `test_login.bat` once to verify login and cache your session.
4. Start the server:
   * Local only: double-click `start.bat`
   * Remote HTTPS via Tailscale Funnel: double-click `start_with_tailscale.bat`
5. Double-click `stop.bat` to stop the server.

### Manual setup (Windows / macOS / Linux)

```bash
git clone https://github.com/trionic1/cronometer-mcp.git
cd cronometer-mcp
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Generate a random secret for `MCP_BEARER_TOKEN` and add your Cronometer credentials in `.env`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Test your connection once, then start the HTTP server:

```bash
python test_login.py
python server.py --transport http --host 127.0.0.1 --port 8787
```

For desktop MCP clients (Claude Desktop, Cursor, etc.), you can run over stdio instead:

```bash
python server.py --transport stdio
```

## Compatible Clients

Because `cronometer-mcp` implements standard MCP over both `stdio` and Streamable HTTP (with OAuth 2.0 + PKCE and Bearer auth), it works with any MCP-compatible AI client without modifying the server:

* **Remote / Web / Mobile (Streamable HTTP + OAuth 2.0):** Gemini (Custom Connected Apps), ChatGPT (Connectors / Developer Mode), Claude Web and Mobile (Custom Connectors)
* **Local / Desktop / CLI (`stdio`):** Claude Desktop, Claude Code, OpenAI Codex CLI, Cursor, Windsurf, VS Code, Antigravity

### Local `stdio` config example (Claude Desktop, Cursor, etc.)

```json
{
  "mcpServers": {
    "cronometer": {
      "command": "/path/to/cronometer-mcp/.venv/bin/python",
      "args": ["/path/to/cronometer-mcp/server.py", "--transport", "stdio"],
      "env": {
        "CRONOMETER_EMAIL": "your-email@example.com",
        "CRONOMETER_PASSWORD": "your-password",
        "CRONOMETER_TZ": "America/Chicago"
      }
    }
  }
}
```

On Windows, point `command` to `C:\\path\\to\\cronometer-mcp\\.venv\\Scripts\\python.exe`.

For **Claude Code**:

```bash
claude mcp add cronometer -- /path/to/cronometer-mcp/.venv/bin/python /path/to/cronometer-mcp/server.py --transport stdio
```

## Connecting from Gemini on your phone

1. Expose port `8787` over HTTPS (for example `tailscale funnel 8787`).
2. In Gemini, go to **Connectors** -> **+ Custom**.
3. Enter:
   * **MCP Server URL:** `https://<your-hostname>.ts.net/mcp`
   * **Client ID:** `cronometer-mcp`
   * **Client secret:** your `MCP_BEARER_TOKEN` from `.env`
4. Click **Next**, enter that same secret on the authorization page, click **Approve & Connect**, and click **Connect**.

## Bundled Agent Skill

This repository includes an optional skill at [`skills/cronometer-food-logger/SKILL.md`](skills/cronometer-food-logger/SKILL.md) for skill-capable agents (Claude, Codex, Antigravity, etc.). It instructs the model to:

* Always log directly to Cronometer instead of stopping at manual macro estimates
* Convert casual portions (scoops, cups, pieces) to exact gram weights using `measure_display` before calling `log_meal` or `log_food`
* Verify the returned `grams`, `daily_consumed`, and `daily_remaining` values and fix mistakes with `remove_diary_entries`

## Security notes

* Never commit `.env` or `%LOCALAPPDATA%\cronometer-mcp\` (which stores cached session and OAuth tokens).
* `--transport http` refuses to start unless `MCP_BEARER_TOKEN` or `MCP_OAUTH_CLIENT_SECRET` is set (pass `--allow-unauthenticated` only for local testing).
* `POST /oauth/authorize` locks out for 5 minutes after 5 failed passcode attempts and restricts `redirect_uri` to `https://` or `http://localhost` / `http://127.0.0.1`.
* Keep `CRONOMETER_DEBUG=0` unless you are actively debugging endpoint payloads locally.

## Disclaimer

This is an unofficial personal project and is not affiliated with, endorsed by, or supported by Cronometer. It relies on Cronometer's undocumented internal mobile endpoints, which may change or break at any time. Use responsibly and avoid spamming `/api/v2/login` (the built-in 12-hour session cache handles this automatically).

## License

[MIT](LICENSE)
