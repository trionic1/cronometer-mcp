from __future__ import annotations

import argparse
import hmac
import json
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
import uvicorn

from config import Config
from cronometer_client import CronometerAPIError, CronometerClient, validate_day
from oauth import OAuthStore, _public_origin

cfg = Config.from_env()
mcp = FastMCP(
    name="cronometer",
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    instructions=(
        "Voice-first Cronometer nutrition & goal assistant. "
        "When the user describes what they ate (e.g. '3 rice cakes and 10g honey'), "
        "call log_meal (or check get_recent_and_custom_foods / search_foods first if it's a 'usual' food). "
        "When they ask to adjust an already-logged food or move it to another meal, use edit_diary_entry. "
        "When they ask to change calorie, protein, carb, fat, or micronutrient goals, use update_macro_goals "
        "or update_nutrition_target. Always report exact calories, macros, and serving grams."
    ),
)

_client: CronometerClient | None = None


def get_client() -> CronometerClient:
    global _client
    if _client is None:
        _client = CronometerClient(cfg)
    return _client


def _fmt(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, default=str)


def _pick_measure_and_grams(food: dict[str, Any], amount: float, unit: str) -> tuple[int, float, str]:
    """Resolve (measure_id, total_grams, matched_measure_name) from get_food() output."""
    unit_l = unit.strip().lower()
    measures = food.get("measures") or []

    if unit_l in {"g", "gram", "grams", "gramme", "grammes"}:
        for m in measures:
            name_l = str(m.get("name") or "").strip().lower()
            if name_l in {"g", "gram", "grams", "gramme", "grammes"} and m.get("measure_id") is not None:
                return int(m["measure_id"]), float(amount), str(m["name"])
        if measures and measures[0].get("measure_id") is not None:
            return int(measures[0]["measure_id"]), float(amount), str(measures[0]["name"])
        raise CronometerAPIError(f"Food {food.get('food_id')} has no measures available")

    for m in measures:
        name = str(m.get("name") or "")
        name_l = name.strip().lower()
        grams_each = float(m.get("grams") or 0)
        if m.get("measure_id") is not None and grams_each > 0 and (unit_l in name_l or name_l in unit_l):
            return int(m["measure_id"]), round(float(amount) * grams_each, 2), name

    for m in measures:
        name = str(m.get("name") or "")
        name_l = name.strip().lower()
        grams_each = float(m.get("grams") or 0)
        if m.get("measure_id") is not None and grams_each > 0 and name_l not in {"g", "gram", "grams"}:
            return int(m["measure_id"]), round(float(amount) * grams_each, 2), name

    if measures and measures[0].get("measure_id") is not None:
        g_each = float(measures[0].get("grams") or 1.0)
        return int(measures[0]["measure_id"]), round(float(amount) * g_each, 2), str(measures[0].get("name") or "")

    raise CronometerAPIError(f"Could not resolve a measure for {food.get('name')!r} unit={unit!r}")


def _item_macros(food: dict[str, Any], grams: float) -> dict[str, float]:
    """Compute approximate calories/macros for `grams` from get_food() nutrients (per 100g)."""
    nutrients = food.get("nutrients") or {}

    def _get(*keys: str) -> float:
        for k in keys:
            val = nutrients.get(k)
            if isinstance(val, dict) and val.get("amount") is not None:
                try:
                    return round(float(val["amount"]) * (grams / 100.0), 1)
                except (TypeError, ValueError):
                    pass
        return 0.0

    return {
        "calories": _get("Energy"),
        "protein_g": _get("Protein"),
        "carbs_g": _get("Carbs", "Carbohydrate"),
        "fat_g": _get("Fat", "Total Fat"),
        "fiber_g": _get("Fiber"),
        "sugar_g": _get("Sugars"),
        "sodium_mg": _get("Sodium"),
    }


@mcp.tool()
async def search_foods(query: str, limit: int = 8) -> str:
    """Search Cronometer's food database and return structured matches with food_id and measure."""
    try:
        hits = await get_client().search_food(query, limit=limit)
        return _fmt({"query": query, "matches": hits})
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def get_recent_and_custom_foods(limit: int = 15) -> str:
    """List your 20 most recently logged foods plus your custom foods, recipes, and saved meals."""
    try:
        return _fmt(await get_client().get_recent_and_custom_foods(limit=limit))
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def get_food_details(food_id: int) -> str:
    """Fetch full nutrition profile (calories, macros, micros, serving measures) for a food_id."""
    try:
        return _fmt(await get_client().get_food(food_id))
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def log_food(
    food_id: int,
    amount: float,
    unit: str = "g",
    measure_id: int | None = None,
    day: str | None = None,
    meal_group: str | None = None,
) -> str:
    """Log a single food entry into Cronometer's diary and return its macros."""
    try:
        client = get_client()
        food = await client.get_food(food_id)
        if measure_id is not None:
            resolved_mid = int(measure_id)
            if unit.strip().lower() in {"g", "gram", "grams"}:
                total_grams = float(amount)
                measure_name = "g"
            else:
                match = next((m for m in food["measures"] if m.get("measure_id") == resolved_mid), None)
                g_each = float(match["grams"]) if match and match.get("grams") else 1.0
                total_grams = round(float(amount) * g_each, 2)
                measure_name = str(match["name"]) if match else unit
        else:
            resolved_mid, total_grams, measure_name = _pick_measure_and_grams(food, amount, unit)

        res = await client.add_serving(
            food_id=food_id,
            measure_id=resolved_mid,
            grams=total_grams,
            day=day,
            group=meal_group,
        )
        return _fmt(
            {
                "status": "logged",
                "entry_id": res["entry_id"],
                "food_id": food_id,
                "name": food["name"],
                "amount": amount,
                "unit": unit,
                "measure": measure_name,
                "grams": res["grams"],
                "meal_group": res["meal_group"],
                "day": res["day"],
                "estimated_macros": _item_macros(food, res["grams"]),
            }
        )
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def log_meal(
    items: list[dict[str, Any]],
    day: str | None = None,
    meal_group: str | None = None,
) -> str:
    """Resolve and log multiple foods in one call from structured descriptions.

    Example items:
      [
        {"query": "rice cakes plain", "amount": 3, "unit": "cake"},
        {"query": "honey", "amount": 10, "unit": "g"}
      ]
    Each item accepts: query (or food_id), amount, unit (default 'g'), optional measure_id.
    """
    client = get_client()
    resolved_day = validate_day(day, cfg.timezone)
    results: list[dict[str, Any]] = []
    meal_totals = {"calories": 0.0, "protein_g": 0.0, "carbs_g": 0.0, "fat_g": 0.0}

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            results.append({"index": idx, "status": "error", "error": "item must be an object"})
            continue
        amount = item.get("amount")
        unit = str(item.get("unit") or "g")
        if not isinstance(amount, (int, float)) or amount <= 0:
            results.append({"index": idx, "status": "error", "error": f"invalid amount: {amount!r}"})
            continue

        try:
            food_id = item.get("food_id")
            if not food_id:
                query = str(item.get("query") or "").strip()
                if not query:
                    raise ValueError("item needs either food_id or query")
                hits = await client.search_food(query, limit=5)
                if not hits:
                    raise CronometerAPIError(f"No matches found for {query!r}")
                food_id = hits[0]["food_id"]

            food = await client.get_food(food_id)
            measure_id = item.get("measure_id")
            if measure_id is not None:
                resolved_mid = int(measure_id)
                if unit.strip().lower() in {"g", "gram", "grams"}:
                    total_grams = float(amount)
                    measure_name = "g"
                else:
                    match = next((m for m in food["measures"] if m.get("measure_id") == resolved_mid), None)
                    g_each = float(match["grams"]) if match and match.get("grams") else 1.0
                    total_grams = round(float(amount) * g_each, 2)
                    measure_name = str(match["name"]) if match else unit
            else:
                resolved_mid, total_grams, measure_name = _pick_measure_and_grams(food, float(amount), unit)

            add_res = await client.add_serving(
                food_id=food_id,
                measure_id=resolved_mid,
                grams=total_grams,
                day=resolved_day,
                group=meal_group,
            )
            macros = _item_macros(food, add_res["grams"])
            for k in meal_totals:
                meal_totals[k] = round(meal_totals[k] + macros[k], 1)

            results.append(
                {
                    "index": idx,
                    "status": "logged",
                    "entry_id": add_res["entry_id"],
                    "food_id": int(food_id),
                    "name": food["name"],
                    "amount": amount,
                    "unit": unit,
                    "measure": measure_name,
                    "grams": add_res["grams"],
                    "macros": macros,
                }
            )
        except (ValueError, CronometerAPIError) as exc:
            results.append({"index": idx, "status": "error", "item": item, "error": str(exc)})

    summary: dict[str, Any] = {
        "day": resolved_day,
        "meal_group": meal_group or cfg.default_group,
        "items": results,
        "meal_totals": meal_totals,
    }
    try:
        daily = await client.get_daily_summary(resolved_day)
        summary["daily_consumed"] = daily["consumed"]
        summary["daily_targets"] = daily["targets"]
        summary["daily_remaining"] = daily["remaining"]
    except CronometerAPIError as exc:
        summary["daily_summary_error"] = str(exc)

    return _fmt(summary)


@mcp.tool()
async def edit_diary_entry(
    entry_id: int,
    grams: float | None = None,
    meal_group: str | None = None,
    measure_id: int | None = None,
    day: str | None = None,
) -> str:
    """Update an existing logged food entry's gram weight, measure, or meal group."""
    try:
        res = await get_client().edit_serving(
            entry_id=entry_id,
            grams=grams,
            measure_id=measure_id,
            group=meal_group,
            day=day,
        )
        return _fmt({"status": "updated", **res})
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def remove_diary_entries(entry_ids: list[int], day: str | None = None) -> str:
    """Delete one or more logged food entries by entry_id (servingId)."""
    try:
        return _fmt(await get_client().remove_entries(entry_ids, day=day))
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def add_diary_note(
    text: str,
    day: str | None = None,
    meal_group: str | None = None,
) -> str:
    """Add a text note to Cronometer's diary (e.g. 'fasted until 1pm' or 'post-workout meal')."""
    try:
        return _fmt(await get_client().add_note(text=text, day=day, group=meal_group))
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def get_daily_summary(day: str | None = None) -> str:
    """Get consumed calories, macros, burned kcal, targets, remaining, entries, and notes."""
    try:
        return _fmt(await get_client().get_daily_summary(day))
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def get_nutrition_targets() -> str:
    """Get all current daily nutrient targets (calories, protein, carbs, fat, vitamins, minerals)."""
    try:
        return _fmt(await get_client().get_nutrition_targets())
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def update_nutrition_target(
    nutrient: str,
    min_amount: float | None = None,
    max_amount: float | None = None,
    custom: bool = True,
    visible: bool = True,
) -> str:
    """Update the daily target for any nutrient (e.g. 'calories', 'protein', 'carbs', 'fat', 'fiber', 'sodium')."""
    try:
        return _fmt(
            await get_client().edit_target(
                nutrient=nutrient,
                min_amount=min_amount,
                max_amount=max_amount,
                custom=custom,
                visible=visible,
            )
        )
    except (ValueError, CronometerAPIError) as exc:
        return _fmt({"error": str(exc)})


@mcp.tool()
async def update_macro_goals(
    calories: float | None = None,
    protein_g: float | None = None,
    carbs_g: float | None = None,
    fat_g: float | None = None,
    net_carbs_g: float | None = None,
) -> str:
    """Update daily calorie and macro goals in one call (pass only the goals you want to change)."""
    client = get_client()
    updates: list[tuple[str, float]] = []
    if calories is not None:
        updates.append(("energy", calories))
    if protein_g is not None:
        updates.append(("protein", protein_g))
    if carbs_g is not None:
        updates.append(("carbs", carbs_g))
    if fat_g is not None:
        updates.append(("fat", fat_g))
    if net_carbs_g is not None:
        updates.append(("net carbs", net_carbs_g))

    if not updates:
        return _fmt({"error": "Provide at least one of calories, protein_g, carbs_g, fat_g, net_carbs_g"})

    results = []
    for name, val in updates:
        try:
            r = await client.edit_target(nutrient=name, min_amount=val, max_amount=val if name == "energy" else None, custom=True, visible=True)
            results.append({"nutrient": name, "status": "updated", "value": val, "id": r["id"]})
        except (ValueError, CronometerAPIError) as exc:
            results.append({"nutrient": name, "status": "error", "error": str(exc)})

    return _fmt({"updates": results})


if cfg.debug:

    @mcp.tool()
    async def debug_probe_endpoint(endpoint: str, payload: dict[str, Any] | None = None) -> str:
        """DEBUG ONLY (CRONOMETER_DEBUG=1): send a raw POST to /api/v2/<endpoint>."""
        try:
            return _fmt(await get_client().probe_raw(endpoint, payload or {}))
        except CronometerAPIError as exc:
            return _fmt({"error": str(exc)})


class BearerAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, oauth_store: OAuthStore) -> None:
        super().__init__(app)
        self._oauth = oauth_store

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        path = request.url.path
        if (
            path == "/health"
            or path.startswith("/.well-known/")
            or path.startswith("/oauth/")
        ):
            return await call_next(request)
        got = request.headers.get("Authorization", "")
        token = got[7:].strip() if got.lower().startswith("bearer ") else ""
        if not self._oauth.verify_bearer(token):
            origin = _public_origin(request, cfg.mcp_public_url)
            return JSONResponse(
                {"error": "unauthorized"},
                status_code=401,
                headers={
                    "WWW-Authenticate": f'Bearer resource_metadata="{origin}/.well-known/oauth-protected-resource"'
                },
            )
        # Gemini may connect to the root URL ("/") instead of "/mcp"; forward both to the MCP handler.
        if path == "/" and request.method in ("GET", "POST", "DELETE"):
            request.scope["path"] = "/mcp"
            request.scope["raw_path"] = b"/mcp"
        return await call_next(request)


def build_http_app(*, allow_unauthenticated: bool = False) -> Starlette:
    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "cronometer-mcp", "api_base": cfg.api_base})

    mcp_app = mcp.streamable_http_app()
    oauth_secret = cfg.mcp_oauth_client_secret
    if not oauth_secret and not allow_unauthenticated:
        raise SystemExit(
            "[ERROR] Refusing to start HTTP MCP server without authentication. "
            "Set MCP_BEARER_TOKEN (or MCP_OAUTH_CLIENT_SECRET) in .env, or pass --allow-unauthenticated for local-only testing."
        )
    routes: list[Any] = [Route("/health", health, methods=["GET"])]
    oauth_store: OAuthStore | None = None
    if oauth_secret:
        oauth_store = OAuthStore(
            client_id=cfg.mcp_oauth_client_id,
            client_secret=oauth_secret,
            static_bearer=cfg.mcp_bearer_token,
            public_url=cfg.mcp_public_url,
        )
        routes.extend(oauth_store.routes())
    routes.append(Mount("/", app=mcp_app))

    app = Starlette(
        routes=routes,
        lifespan=mcp_app.router.lifespan_context,
    )
    if oauth_store is not None:
        app.add_middleware(BearerAuthMiddleware, oauth_store=oauth_store)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Cronometer MCP Server")
    parser.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default="stdio",
        help="stdio for desktop MCP clients, http for remote mobile AI connectors (/mcp)",
    )
    parser.add_argument("--host", default=cfg.mcp_host)
    parser.add_argument("--port", type=int, default=cfg.mcp_port)
    parser.add_argument(
        "--allow-unauthenticated",
        action="store_true",
        help="Allow starting HTTP server without MCP_BEARER_TOKEN (local testing only)",
    )
    args = parser.parse_args()

    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        uvicorn.run(
            build_http_app(allow_unauthenticated=args.allow_unauthenticated),
            host=args.host,
            port=args.port,
            log_level="info",
        )


if __name__ == "__main__":
    main()
