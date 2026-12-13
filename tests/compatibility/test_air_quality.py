# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

from types import SimpleNamespace

import pytest

from app.config import settings
from app.skills.air_quality import AirQualitySkill


class _Resp:
    def __init__(self, status, payload, text=""):
        self.status_code, self._p, self.text = status, payload, text

    def json(self):
        return self._p


class _Client:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, params=None, json=None, headers=None):
        self.calls.append(("POST", url, json))
        return self.responses.pop(0)

    async def get(self, url, params=None, headers=None):
        self.calls.append(("GET", url, params))
        return self.responses.pop(0)


def _ctx():
    return SimpleNamespace(extra={"client_location": {"lat": 39.95, "lng": 32.88}}, db=None)


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setattr(settings, "google_maps_api_key", "k")


@pytest.mark.asyncio
async def test_reports_indexes_advice_and_pollen(monkeypatch):
    aq = {"indexes": [{"displayName": "Universal AQI", "aqiDisplay": "38", "category": "Moderate air quality",
                       "dominantPollutant": "pm25"}],
          "healthRecommendations": {"generalPopulation": "Limit long outdoor exertion.",
                                    "athletes": "Train indoors today."}}
    pollen = {"dailyInfo": [{"date": {"year": 2030, "month": 4, "day": 2},
                             "pollenTypeInfo": [{"displayName": "Tree", "indexInfo": {"category": "High", "value": 4}},
                                                {"displayName": "Grass"}]}]}
    fake = _Client([_Resp(200, aq), _Resp(200, pollen)])
    monkeypatch.setattr("app.skills.air_quality.httpx.AsyncClient", lambda *a, **k: fake)
    out = await AirQualitySkill().execute({}, _ctx())
    assert "Universal AQI: 38 (Moderate air quality), dominant pm25" in out
    assert "exercise: Train indoors today." in out
    assert "pollen 2030-04-02: Tree High (4/5)" in out
    assert fake.calls[0][2]["location"] == {"latitude": 39.95, "longitude": 32.88}


@pytest.mark.asyncio
async def test_disabled_api_is_reported_as_setup(monkeypatch):
    fake = _Client([_Resp(403, {}), _Resp(403, {})])
    monkeypatch.setattr("app.skills.air_quality.httpx.AsyncClient", lambda *a, **k: fake)
    out = await AirQualitySkill().execute({"pollen_days": 1}, _ctx())
    assert "enable the Air Quality API" in out and "enable the Pollen API" in out
