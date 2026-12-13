# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Air quality + pollen skill (Tier 1) — Google Maps Platform Air Quality and
Pollen APIs, on the same Maps key as routing.

Open-Meteo (skills/weather.py) answers "will it rain"; this answers "is the air
fit to run in" and "will my allergies be bad", which a forecast cannot. Ankara's
winter smog is the case it was added for: the local Turkish index and Google's
health advice say whether to skip the outdoor run, open the window or wear a
mask. Both APIs must be enabled on the key's Google Cloud project; when they
are not, the tool says exactly that instead of guessing.
"""

import logging
from typing import Any

import httpx

from app.config import settings
from app.core.context import AgentContext
from app.schemas.llm import ProviderError
from app.skills.base import Skill

logger = logging.getLogger(__name__)

_AQ_URL = "https://airquality.googleapis.com/v1/currentConditions:lookup"
_POLLEN_URL = "https://pollen.googleapis.com/v1/forecast:lookup"
_TIMEOUT = httpx.Timeout(12.0, connect=6.0)


class AirQualitySkill(Skill):
    name = "air_quality"
    deferred = True
    search_keywords = "air quality aqi pollution smog hava kalitesi kirlilik pollen allergy polen alerji mask run outside"
    description = (
        "Reports the current air quality (Google's index plus the local Turkish index, the "
        "dominant pollutant and Google's health advice) and the pollen forecast for the next "
        "days (grass, tree and weed levels) at the owner's location or a saved place. Use it "
        "when the owner asks whether the air is clean, whether it is a good idea to run or "
        "exercise outside, whether to open the windows or wear a mask, or how bad allergies or "
        "pollen will be, and in morning briefings when air or pollen is notably bad. Do NOT use "
        "it for temperature, rain or wind (use the weather tool). Returns a short plain-text "
        "readout: index values with their category, dominant pollutant, health advice, and per-"
        "day pollen levels; Google gives no pollen data for some regions and seasons, which the "
        "result says plainly."
    )
    read_only = True
    requires_network = True
    input_schema = {
        "type": "object",
        "properties": {
            "near": {
                "type": "string",
                "description": "Where: a saved place's exact name, an address, or '{\"lat\":..,\"lng\":..}'. OMIT for the owner's current location (falls back to home).",
            },
            "pollen_days": {
                "type": "integer",
                "description": "Days of pollen forecast, 0–5 (0 skips pollen). Default 2.",
                "default": 2,
            },
        },
    }

    async def execute(self, args: dict, context: AgentContext) -> str:
        if not settings.google_maps_api_key:
            return "air_quality is unavailable — no Google Maps key is configured (GOOGLE_MAPS_API_KEY)."
        # Shared point resolution: saved places, live location, home, Places lookup.
        from app.skills.navigation import _language, _resolve_point
        days = min(max(int(args.get("pollen_days", 2) or 0), 0), 5)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                point, why = await _resolve_point(client, args.get("near"), context, allow_defaults=True)
                if why.startswith("api:"):
                    return f"air_quality: Google refused the place lookup — {why[4:]}."
                if point is None:
                    return ("air_quality: no location — the owner shared none this turn, no home is "
                            "configured, or the place named couldn't be found. Ask which place to check.")
                lang = _language()
                aq = await client.post(_AQ_URL, params={"key": settings.google_maps_api_key}, json={
                    "location": {"latitude": point["lat"], "longitude": point["lng"]},
                    "extraComputations": ["HEALTH_RECOMMENDATIONS", "LOCAL_AQI",
                                          "DOMINANT_POLLUTANT_CONCENTRATION"],
                    "languageCode": lang,
                })
                pollen = None
                if days:
                    pollen = await client.get(_POLLEN_URL, params={
                        "key": settings.google_maps_api_key,
                        "location.latitude": point["lat"], "location.longitude": point["lng"],
                        "days": days, "plantsDescription": "false", "languageCode": lang,
                    })
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            return f"air_quality: couldn't reach Google ({type(e).__name__})."
        except Exception as e:  # noqa: BLE001
            raise ProviderError("request_failed", f"air_quality: request failed ({type(e).__name__}: {e}).")

        where = point.get("place") or f"[{point['lat']:.4f},{point['lng']:.4f}]"
        lines = [f"AIR — {where}"]
        lines += _air_lines(aq)
        if pollen is not None:
            lines += _pollen_lines(pollen)
        return "\n".join(lines)


def _refused(resp: Any, api: str) -> str | None:
    if resp.status_code == 403:
        return (f"{api} API refused (HTTP 403) — it is not enabled on the Maps key's Google Cloud "
                f"project. Tell the owner to enable the {api} API there; this is setup, not an outage.")
    if resp.status_code != 200:
        return f"{api} API returned HTTP {resp.status_code}: {resp.text[:160]}"
    return None


def _air_lines(resp: Any) -> list[str]:
    err = _refused(resp, "Air Quality")
    if err:
        return [err]
    body = resp.json()
    out = []
    for idx in body.get("indexes") or []:
        name = idx.get("displayName") or idx.get("code")
        aqi = idx.get("aqiDisplay") or idx.get("aqi")
        cat = idx.get("category") or ""
        dom = idx.get("dominantPollutant")
        out.append(f"- {name}: {aqi} ({cat})" + (f", dominant {dom}" if dom else ""))
    for p in body.get("pollutants") or []:
        conc = p.get("concentration") or {}
        if conc.get("value") is not None:
            out.append(f"- {p.get('displayName') or p.get('code')}: {conc['value']} {conc.get('units', '').lower().replace('_', ' ')}")
    advice = body.get("healthRecommendations") or {}
    if advice.get("generalPopulation"):
        out.append(f"advice: {advice['generalPopulation']}")
    if advice.get("athletes"):
        out.append(f"exercise: {advice['athletes']}")
    return out or ["air quality: no data for this location."]


def _pollen_lines(resp: Any) -> list[str]:
    err = _refused(resp, "Pollen")
    if err:
        return [err]
    out = []
    for day in resp.json().get("dailyInfo") or []:
        d = day.get("date") or {}
        date = f"{d.get('year', '')}-{d.get('month', 0):02d}-{d.get('day', 0):02d}"
        bits = []
        for t in day.get("pollenTypeInfo") or []:
            info = t.get("indexInfo")
            if info:
                bits.append(f"{t.get('displayName') or t.get('code')} {info.get('category', '?')} ({info.get('value', '?')}/5)")
        out.append(f"pollen {date}: " + ("; ".join(bits) if bits else "no pollen data (off-season or not covered here)"))
    return out or ["pollen: no forecast for this location."]
