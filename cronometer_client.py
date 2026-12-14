from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from config import Config

# Verified live against https://mobile.cronometer.com (Cronometer Android 4.60.8 / versionCode 4216).
DIARY_GROUPS: dict[str, int] = {
    "uncategorized": 0,
    "breakfast": 1,
    "lunch": 2,
    "dinner": 3,
    "snacks": 4,
    "snack": 4,
}
GROUP_NAMES: dict[int, str] = {
    0: "Uncategorized",
    1: "Breakfast",
    2: "Lunch",
    3: "Dinner",
    4: "Snacks",
}

# Verified against live /api/v2/get_nutrients
COMMON_NUTRIENT_IDS: dict[str, tuple[int, str]] = {
    "energy": (208, "kcal"),
    "calories": (208, "kcal"),
    "kcal": (208, "kcal"),
    "protein": (203, "g"),
    "fat": (204, "g"),
    "fats": (204, "g"),
    "carbs": (205, "g"),
    "carbohydrates": (205, "g"),
    "net carbs": (-1205, "g"),
    "net_carbs": (-1205, "g"),
    "fiber": (291, "g"),
    "sugars": (269, "g"),
    "sugar": (269, "g"),
    "sodium": (307, "mg"),
    "potassium": (306, "mg"),
    "calcium": (301, "mg"),
    "iron": (303, "mg"),
    "magnesium": (304, "mg"),
    "zinc": (309, "mg"),
    "vitamin c": (401, "mg"),
    "vitamin d": (328, "IU"),
    "vitamin b12": (418, "ug"),
    "folate": (417, "ug"),
    "caffeine": (262, "mg"),
    "water": (255, "g"),
}


class CronometerAPIError(RuntimeError):
    """Raised when Cronometer API returns an error or unexpected payload."""


def validate_day(day: str | None, tz_name: str) -> str:
    if day is None or not day.strip():
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = dt.timezone.utc
        return dt.datetime.now(tz).strftime("%Y-%m-%d")
    cleaned = day.strip().lower()
    if cleaned == "today":
        return validate_day(None, tz_name)
    if cleaned == "yesterday":
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = dt.timezone.utc
        return (dt.datetime.now(tz).date() - dt.timedelta(days=1)).isoformat()
    dt.date.fromisoformat(cleaned)
    return cleaned


def validate_positive_finite(value: float, label: str) -> float:
    if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{label} must be a positive finite number, got {value!r}")
    return float(value)


def validate_nonneg_finite(value: float, label: str) -> float:
    if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{label} must be a non-negative finite number, got {value!r}")
    return float(value)


def resolve_diary_group(group: str | int | None, default_group: str = "Uncategorized") -> int:
    if group is None:
        group = default_group
    if isinstance(group, int):
        if group in GROUP_NAMES:
            return group
        return 0
    g = str(group).strip().lower()
    if g.isdigit() and int(g) in GROUP_NAMES:
        return int(g)
    return DIARY_GROUPS.get(g, 0)


class CronometerClient:
    """Async client for Cronometer mobile API v2 (JSON-RPC) + v3 (REST targets/delete).

    Verified live against Cronometer Android 4.60.8 (versionCode 4216):
      * /api/v2/<method> uses POST with `auth` block in the JSON body + `x-crono-session` header.
      * /api/v3/user/{userId}/targets (GET) and /api/v3/user/{userId}/diary-entries (DELETE)
        use `x-crono-session` header.
    """

    def __init__(self, config: Config) -> None:
        self._cfg = config
        self._origin = config.api_base.replace("/api/v2", "").rstrip("/")
        self._app_auth = {
            "api": 3,
            "os": "Android",
            "build": "4216",
            "flavour": "free",
        }
        self._http = httpx.AsyncClient(
            base_url=self._origin,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": config.user_agent,
            },
            timeout=config.http_timeout_s,
            follow_redirects=False,
        )
        self._auth_token: str | None = config.auth_token
        self._user_id: int | None = None
        self._logged_in = False
        self._cache_path: Path | None = None
        if config.email:
            digest = hashlib.sha256(config.email.lower().encode()).hexdigest()[:16]
            cache_dir = Path(os.getenv("LOCALAPPDATA") or tempfile.gettempdir()) / "cronometer-mcp"
            self._cache_path = cache_dir / f"session-{digest}.json"

    def _load_cached_session(self) -> bool:
        if not self._cache_path:
            return False
        try:
            blob = json.loads(self._cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if time.time() - float(blob.get("created_at") or 0) > 12 * 3600:
            return False
        uid = blob.get("user_id")
        tok = blob.get("token")
        if not uid or not tok:
            return False
        self._user_id = int(uid)
        self._auth_token = str(tok)
        self._logged_in = True
        return True

    def _save_cached_session(self) -> None:
        if not self._cache_path or not self._user_id or not self._auth_token:
            return
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_text(
                json.dumps({"user_id": self._user_id, "token": self._auth_token, "created_at": time.time()}),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _clear_cached_session(self) -> None:
        if self._cache_path:
            try:
                self._cache_path.unlink(missing_ok=True)
            except OSError:
                pass

    async def aclose(self) -> None:
        await self._http.aclose()

    def _headers(self) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self._auth_token:
            h["x-crono-session"] = self._auth_token
        return h

    def _auth_block(self) -> dict[str, Any]:
        return {
            "userId": self._user_id,
            "token": self._auth_token,
            **self._app_auth,
        }

    def _extract_session(self, data: dict[str, Any]) -> None:
        for key in ("sessionKey", "token", "auth_token", "auth", "session_key"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                self._auth_token = val.strip()
                break
        for key in ("id", "userid", "user_id", "userId"):
            val = data.get(key)
            if val is not None and str(val).strip().isdigit():
                self._user_id = int(str(val).strip())
                break

    async def _post_v2(self, method: str, *, require_auth: bool = True, **body: Any) -> dict[str, Any]:
        ep = method.strip().lstrip("/")
        if require_auth:
            await self.ensure_auth()

        payload: dict[str, Any] = dict(body)
        if require_auth:
            payload["auth"] = self._auth_block()

        resp = await self._http.post(f"/api/v2/{ep}", json=payload, headers=self._headers())
        if resp.status_code in (401, 403) and require_auth:
            self._logged_in = False
            self._clear_cached_session()
            await self.login()
            payload["auth"] = self._auth_block()
            resp = await self._http.post(f"/api/v2/{ep}", json=payload, headers=self._headers())

        if resp.status_code >= 400:
            raise CronometerAPIError(f"HTTP {resp.status_code} from {ep}: {resp.text[:300]}")

        try:
            data = resp.json()
        except ValueError as exc:
            raise CronometerAPIError(f"Non-JSON response from {ep}: {resp.text[:300]}") from exc

        if not isinstance(data, dict):
            return {"result": "OK", "data": data}

        if data.get("result") == "FAIL":
            err = data.get("error") or data.get("message") or str(data)
            raise CronometerAPIError(f"{ep} failed: {err}")

        return data

    async def login(self) -> dict[str, Any]:
        if not self._cfg.email or not self._cfg.password:
            raise CronometerAPIError(
                "Missing credentials. Set CRONOMETER_EMAIL and CRONOMETER_PASSWORD in your .env file."
            )

        payload = {
            "email": self._cfg.email,
            "password": self._cfg.password,
            "timezone": self._cfg.timezone,
            "userCode": None,
            "build": "4.60.8 b4216-a",
            "device": "Android 15, SM-S931U1",
            "firebaseToken": "",
            "features": {},
            "auth": {"userId": None, "token": None, **self._app_auth},
            "lastSeen": 0,
            "config": {"call_version": 2},
        }
        data = await self._post_v2("login", require_auth=False, **payload)
        self._extract_session(data)
        if not self._user_id or not self._auth_token:
            raise CronometerAPIError("login succeeded but response missing id or sessionKey")
        self._logged_in = True
        self._save_cached_session()
        return data

    async def ensure_auth(self) -> None:
        if not self._logged_in:
            if self._load_cached_session():
                return
            await self.login()

    async def search_food(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        q = query.strip()
        if not q:
            raise ValueError("query must not be empty")
        limit = max(1, min(int(limit), 25))
        data = await self._post_v2("find_food", query=q, tab="ALL", sources=["All"])
        hits: list[dict[str, Any]] = []
        for row in (data.get("foods") or [])[:limit]:
            if not isinstance(row, dict) or row.get("id") is None:
                continue
            hits.append(
                {
                    "food_id": int(row["id"]),
                    "name": row.get("name") or "",
                    "source": row.get("source") or "",
                    "measure_id": row.get("measureId"),
                    "measure_display": row.get("measureDisplayName") or "",
                    "score": float(row.get("score") or 0.0),
                }
            )
        return hits

    async def get_recent_and_custom_foods(self, limit: int = 15) -> dict[str, Any]:
        limit = max(1, min(int(limit), 30))
        rec_raw = await self._post_v2("get_recent_foods")
        recent: list[dict[str, Any]] = []
        for s in (rec_raw.get("servings") or [])[:limit]:
            if not isinstance(s, dict):
                continue
            food = s.get("food") or {}
            if not isinstance(food, dict) or food.get("id") is None:
                continue
            recent.append(
                {
                    "food_id": int(food["id"]),
                    "name": food.get("name") or "",
                    "source": food.get("source") or "",
                    "count": s.get("count", 1),
                }
            )

        my_raw = await self._post_v2("get_myfoods")
        custom_foods = [
            {"food_id": f.get("id"), "name": f.get("name") or ""}
            for f in (my_raw.get("foods") or [])[:limit]
            if isinstance(f, dict)
        ]
        recipes = [
            {"food_id": r.get("id"), "name": r.get("name") or ""}
            for r in (my_raw.get("recipes") or [])[:limit]
            if isinstance(r, dict)
        ]
        meals = [
            {"meal_id": m.get("id"), "name": m.get("name") or ""}
            for m in (my_raw.get("meals") or [])[:limit]
            if isinstance(m, dict)
        ]
        return {
            "recent_foods": recent,
            "custom_foods": custom_foods,
            "recipes": recipes,
            "meals": meals,
        }

    async def get_food(self, food_id: int | str) -> dict[str, Any]:
        fid = int(str(food_id).strip())
        f = await self._post_v2("get_food", id=fid)
        measures = [
            {
                "measure_id": m.get("id"),
                "name": m.get("displayName") or "",
                "grams": float(m.get("amount") or 0),
            }
            for m in (f.get("measures") or [])
            if isinstance(m, dict)
        ]
        nutrients: dict[str, dict[str, Any]] = {}
        for n in (f.get("nutrients") or []):
            if not isinstance(n, dict):
                continue
            key = n.get("name") or f"nutrient_{n.get('nutrientId')}"
            nutrients[key] = {"amount": n.get("amount", 0), "unit": n.get("unit", "")}
        return {
            "food_id": fid,
            "name": f.get("name") or "",
            "source": f.get("source") or "",
            "measures": measures,
            "nutrients": nutrients,
        }

    async def add_serving(
        self,
        *,
        food_id: int | str,
        measure_id: int | str,
        grams: float,
        day: str | None = None,
        group: str | int | None = None,
    ) -> dict[str, Any]:
        await self.ensure_auth()
        fid = int(str(food_id).strip())
        mid = int(str(measure_id).strip())
        g = round(validate_positive_finite(grams, "grams"), 2)
        resolved_day = validate_day(day, self._cfg.timezone)
        group_id = resolve_diary_group(group, self._cfg.default_group)

        serving = {
            "userId": self._user_id,
            "foodId": fid,
            "measureId": mid,
            "grams": g,
            "day": resolved_day,
            "diaryGroup": group_id,
            "order": (group_id << 16) | 1,
            "idempotencyKey": str(uuid.uuid4()),
        }
        res = await self._post_v2("add_serving", serving=serving)
        entry_id = res.get("servingId") or res.get("id")
        return {
            "entry_id": entry_id,
            "day": resolved_day,
            "meal_group": GROUP_NAMES.get(group_id, "Uncategorized"),
            "food_id": fid,
            "measure_id": mid,
            "grams": g,
            "raw": res,
        }

    async def edit_serving(
        self,
        *,
        entry_id: int,
        grams: float | None = None,
        measure_id: int | None = None,
        group: str | int | None = None,
        day: str | None = None,
    ) -> dict[str, Any]:
        await self.ensure_auth()
        resolved_day = validate_day(day, self._cfg.timezone)
        raw = await self._post_v2("get_diary", day=resolved_day)
        existing = next(
            (e for e in (raw.get("diary") or []) if isinstance(e, dict) and e.get("servingId") == int(entry_id)),
            None,
        )
        if existing is None:
            raise CronometerAPIError(f"No serving entry_id={entry_id} found on {resolved_day}")

        cur_group = existing.get("diaryGroup")
        if cur_group is None:
            cur_group = (int(existing.get("order") or 0)) >> 16
        group_id = resolve_diary_group(group, self._cfg.default_group) if group is not None else int(cur_group)
        new_grams = round(validate_positive_finite(grams, "grams"), 2) if grams is not None else float(existing.get("grams") or 0)
        new_mid = int(measure_id) if measure_id is not None else int(existing.get("measureId"))

        serving = {
            "servingId": int(entry_id),
            "userId": self._user_id,
            "foodId": int(existing["foodId"]),
            "measureId": new_mid,
            "grams": new_grams,
            "day": resolved_day,
            "diaryGroup": group_id,
            "order": (group_id << 16) | 1,
        }
        res = await self._post_v2("edit_serving", serving=serving)
        return {
            "entry_id": int(entry_id),
            "food_id": int(existing["foodId"]),
            "food_name": existing.get("foodName") or "",
            "measure_id": new_mid,
            "grams": new_grams,
            "meal_group": GROUP_NAMES.get(group_id, "Uncategorized"),
            "day": resolved_day,
            "raw": res,
        }

    async def add_note(
        self,
        *,
        text: str,
        day: str | None = None,
        group: str | int | None = None,
    ) -> dict[str, Any]:
        await self.ensure_auth()
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("text must not be empty")
        resolved_day = validate_day(day, self._cfg.timezone)
        group_id = resolve_diary_group(group, self._cfg.default_group)
        res = await self._post_v2(
            "add_note",
            note={
                "userId": self._user_id,
                "text": cleaned,
                "day": resolved_day,
                "diaryGroup": group_id,
                "order": (group_id << 16) | 1,
            },
        )
        return {
            "status": "logged",
            "day": resolved_day,
            "meal_group": GROUP_NAMES.get(group_id, "Uncategorized"),
            "text": cleaned,
            "raw": res,
        }

    async def remove_entries(self, entry_ids: list[int | str], day: str | None = None) -> dict[str, Any]:
        await self.ensure_auth()
        resolved_day = validate_day(day, self._cfg.timezone)
        wanted = {str(i).strip() for i in entry_ids if str(i).strip()}
        if not wanted:
            raise ValueError("entry_ids must not be empty")
        raw = await self._post_v2("get_diary", day=resolved_day)
        to_delete = [e for e in (raw.get("diary") or []) if str(e.get("servingId")) in wanted]
        if not to_delete:
            return {"removed": [], "count": 0, "day": resolved_day}

        r = await self._http.request(
            "DELETE",
            f"/api/v3/user/{self._user_id}/diary-entries",
            json={"diaryEntries": to_delete},
            headers=self._headers(),
        )
        if r.status_code not in (200, 204):
            raise CronometerAPIError(f"delete failed HTTP {r.status_code}: {r.text[:300]}")
        return {
            "removed": [e.get("servingId") for e in to_delete],
            "count": len(to_delete),
            "day": resolved_day,
        }

    async def get_daily_summary(self, day: str | None = None) -> dict[str, Any]:
        resolved_day = validate_day(day, self._cfg.timezone)
        raw = await self._post_v2("get_diary", day=resolved_day)
        summary = raw.get("summary") or {}
        consumed = summary.get("consumed") or {}
        macros = summary.get("macros") or {}
        burned = summary.get("burned") or {}

        entries = []
        notes = []
        for e in (raw.get("diary") or []):
            if not isinstance(e, dict):
                continue
            grp = e.get("diaryGroup")
            if grp is None:
                grp = (int(e.get("order") or 0)) >> 16
            if e.get("type") == "Serving":
                entries.append(
                    {
                        "entry_id": e.get("servingId"),
                        "food_id": e.get("foodId"),
                        "food_name": e.get("foodName") or "",
                        "measure_id": e.get("measureId"),
                        "grams": float(e.get("grams") or 0),
                        "meal_group": GROUP_NAMES.get(int(grp), "Uncategorized"),
                    }
                )
            elif e.get("type") == "Note":
                notes.append(
                    {
                        "note_id": e.get("id"),
                        "text": e.get("text") or "",
                        "meal_group": GROUP_NAMES.get(int(grp), "Uncategorized"),
                    }
                )

        def _num(v: Any) -> float:
            try:
                return round(float(v), 1) if v is not None else 0.0
            except (TypeError, ValueError):
                return 0.0

        eaten = {
            "calories": _num(consumed.get("total")),
            "protein_g": _num(consumed.get("protein_g")),
            "carbs_g": _num(consumed.get("carbs_g")),
            "fat_g": _num(consumed.get("fat_g")),
        }
        targets = {
            "calories": _num(macros.get("energy")),
            "protein_g": _num(macros.get("protein")),
            "carbs_g": _num(macros.get("carbs")),
            "fat_g": _num(macros.get("fat")),
        }
        remaining = {k: round(targets[k] - eaten[k], 1) if targets[k] else None for k in eaten}

        return {
            "day": resolved_day,
            "consumed": eaten,
            "targets": targets,
            "remaining": remaining,
            "burned_kcal": _num(burned.get("total")),
            "deficit_kcal": _num(consumed.get("deficit_kcal")),
            "entry_count": len(entries),
            "entries": entries,
            "notes": notes,
        }

    async def get_nutrition_targets(self) -> dict[str, Any]:
        await self.ensure_auth()
        r_t = await self._http.get(f"/api/v3/user/{self._user_id}/targets", headers=self._headers())
        if r_t.status_code in (401, 403):
            self._logged_in = False
            self._clear_cached_session()
            await self.login()
            r_t = await self._http.get(f"/api/v3/user/{self._user_id}/targets", headers=self._headers())
        if r_t.status_code >= 400:
            raise CronometerAPIError(f"GET /targets failed HTTP {r_t.status_code}: {r_t.text[:300]}")
        targets_list = r_t.json()

        nut_raw = await self._post_v2("get_nutrients", day=validate_day(None, self._cfg.timezone))
        by_id = {
            n["id"]: {"name": n.get("name"), "unit": n.get("unit"), "category": n.get("category")}
            for n in (nut_raw.get("nutrients") or [])
            if isinstance(n, dict) and n.get("id") is not None
        }

        enriched = []
        for t in targets_list:
            if not isinstance(t, dict):
                continue
            nid = t.get("id")
            meta = by_id.get(nid, {})
            enriched.append(
                {
                    "id": nid,
                    "name": meta.get("name") or f"nutrient_{nid}",
                    "unit": meta.get("unit") or "",
                    "category": meta.get("category") or "",
                    "min": t.get("min"),
                    "max": t.get("max"),
                    "custom": bool(t.get("custom")),
                    "visible": bool(t.get("vis")),
                }
            )
        return {"targets": enriched}

    async def resolve_nutrient_id(self, nutrient: str | int) -> tuple[int, str, str]:
        if isinstance(nutrient, int) or (isinstance(nutrient, str) and nutrient.strip().lstrip("-").isdigit()):
            nid = int(str(nutrient).strip())
            return nid, str(nid), ""
        key = str(nutrient).strip().lower()
        if key in COMMON_NUTRIENT_IDS:
            nid, unit = COMMON_NUTRIENT_IDS[key]
            return nid, key, unit
        nut_raw = await self._post_v2("get_nutrients", day=validate_day(None, self._cfg.timezone))
        for n in (nut_raw.get("nutrients") or []):
            if not isinstance(n, dict):
                continue
            name = str(n.get("name") or "")
            if name.lower() == key or key in name.lower():
                return int(n["id"]), name, str(n.get("unit") or "")
        raise ValueError(f"Unknown nutrient {nutrient!r}")

    async def edit_target(
        self,
        *,
        nutrient: str | int,
        min_amount: float | None = None,
        max_amount: float | None = None,
        custom: bool = True,
        visible: bool = True,
    ) -> dict[str, Any]:
        nid, name, unit = await self.resolve_nutrient_id(nutrient)
        payload: dict[str, Any] = {
            "id": nid,
            "cus": bool(custom),
            "vis": bool(visible),
        }
        if min_amount is not None:
            payload["min"] = validate_nonneg_finite(min_amount, "min_amount")
        if max_amount is not None:
            payload["max"] = validate_nonneg_finite(max_amount, "max_amount")
        res = await self._post_v2("edit_target", **payload)
        return {
            "status": "updated",
            "id": nid,
            "name": name,
            "unit": unit,
            "min": payload.get("min"),
            "max": payload.get("max"),
            "custom": bool(custom),
            "visible": bool(visible),
            "raw": res,
        }

    async def probe_raw(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self._cfg.debug:
            raise CronometerAPIError("probe_raw is disabled; set CRONOMETER_DEBUG=1 to enable")
        return await self._post_v2(endpoint, **payload)
