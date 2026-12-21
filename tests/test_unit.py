"""Unit tests for the Swiss Road & Mobility MCP Server (OPS-001).

These tests mock all HTTP traffic with `respx` and run fully offline — they
are the suite that runs in CI on every PR (`pytest -m "not live"`). The
companion `test_integration.py` / `test_phase3.py` hit the real APIs and are
marked `@pytest.mark.live` (nightly / manual only).

Coverage per layer:
  - api_infrastructure: pure logic (haversine, RateLimiter, SimpleCache) +
    HTTP error mapping (500 -> APIError).
  - shared_mobility: nearby search, availability filter, providers, malformed
    response handling.
  - ev_charging: distance filtering + status enrichment, overall statistics.
  - geo_admin: address geocoding happy-path + empty result.
"""

import httpx
import pytest
import respx
from fixture_data import fixture_json, fixture_text

from swiss_road_mobility_mcp import api_infrastructure, ev_charging, geo_admin, multimodal, shared_mobility
from swiss_road_mobility_mcp.api_infrastructure import (
    APIError,
    MobilityHTTPClient,
    RateLimiter,
    SimpleCache,
    haversine_km,
)
from swiss_road_mobility_mcp.shared_mobility import BASE_URL


@pytest.fixture
async def client():
    c = MobilityHTTPClient()
    yield c
    await c.close()


# ===========================================================================
# api_infrastructure — pure logic (no network)
# ===========================================================================


class TestInfraPureLogic:
    def test_haversine_zero_distance(self):
        assert haversine_km(47.3769, 8.5417, 47.3769, 8.5417) == pytest.approx(0.0, abs=1e-9)

    def test_haversine_known_distance_zurich_bern(self):
        # Zürich HB -> Bern HB ist ~95 km Luftlinie.
        d = haversine_km(47.3769, 8.5417, 46.9480, 7.4474)
        assert 90 < d < 100

    def test_rate_limiter_blocks_after_max(self):
        rl = RateLimiter(max_requests=2, window_seconds=60)
        assert rl.can_proceed()
        rl.record()
        rl.record()
        assert not rl.can_proceed()
        assert rl.wait_time() > 0

    def test_cache_set_get_roundtrip(self):
        cache = SimpleCache()
        cache.set("p", {"q": 1}, {"v": 42}, ttl=60)
        assert cache.get("p", {"q": 1}) == {"v": 42}

    def test_cache_miss_returns_none(self):
        cache = SimpleCache()
        assert cache.get("p", {"q": "absent"}) is None

    def test_cache_expired_returns_none(self):
        cache = SimpleCache()
        cache.set("p", {"q": 1}, {"v": 1}, ttl=0)  # expires immediately
        assert cache.get("p", {"q": 1}) is None


class TestInfraHTTP:
    @respx.mock
    async def test_get_json_maps_500_to_apierror(self, client):
        respx.get("https://data.geo.admin.ch/data").respond(500, text="boom")
        with pytest.raises(APIError):
            await client.get_json("https://data.geo.admin.ch/data")

    @respx.mock
    async def test_get_json_caches_second_call(self, client):
        route = respx.get("https://data.geo.admin.ch/data").respond(200, json={"ok": True})
        first = await client.get_json("https://data.geo.admin.ch/data", cache_prefix="t", cache_ttl=60)
        second = await client.get_json("https://data.geo.admin.ch/data", cache_prefix="t", cache_ttl=60)
        assert first == second == {"ok": True}
        assert route.call_count == 1  # second call served from cache

    @respx.mock
    async def test_get_json_cached_eine_leere_antwort_standardmaessig(self, client):
        """Die Vorgabe bleibt: Fuer die meisten Quellen ist `[]` eine Auskunft."""
        route = respx.get("https://data.geo.admin.ch/data").respond(200, json=[])
        for _ in range(2):
            assert await client.get_json("https://data.geo.admin.ch/data", cache_prefix="t", cache_ttl=60) == []
        assert route.call_count == 1

    @respx.mock
    async def test_get_json_ohne_cache_empty_fragt_bei_leerer_antwort_erneut(self, client):
        """Sonst haelt der Cache eine Stoerung fest, die die Quelle laengst behoben hat."""
        route = respx.get("https://data.geo.admin.ch/data").mock(
            side_effect=[httpx.Response(200, json=[]), httpx.Response(200, json=[1])]
        )
        erste = await client.get_json("https://data.geo.admin.ch/data", cache_prefix="t", cache_empty=False)
        zweite = await client.get_json("https://data.geo.admin.ch/data", cache_prefix="t", cache_empty=False)
        assert (erste, zweite) == ([], [1])
        assert route.call_count == 2

    @respx.mock
    async def test_get_json_page_nennt_die_naechste_seite_auch_aus_dem_cache(self, client):
        """Ein Cache-Treffer ohne Fortsetzung liesse die Liste still nach Seite 1 enden."""
        route = respx.get("https://data.geo.admin.ch/data").respond(
            200, json=[1], headers={"Link": '<https://data.geo.admin.ch/data?offset=1>; rel="next"'}
        )
        for _ in range(2):
            daten, naechste = await client.get_json_page("https://data.geo.admin.ch/data", cache_prefix="t")
            assert (daten, naechste) == ([1], "https://data.geo.admin.ch/data?offset=1")
        assert route.call_count == 1

    @respx.mock
    async def test_get_json_page_ohne_link_kopf_ist_die_letzte_seite(self, client):
        respx.get("https://data.geo.admin.ch/data").respond(200, json=[1])
        assert await client.get_json_page("https://data.geo.admin.ch/data") == ([1], None)

    @respx.mock
    async def test_get_json_ohne_cache_empty_cached_eine_gefuellte_antwort(self, client):
        """Gegenprobe: Ausgelassen wird nur die leere Antwort, nicht jede."""
        route = respx.get("https://data.geo.admin.ch/data").respond(200, json=[1])
        for _ in range(2):
            await client.get_json("https://data.geo.admin.ch/data", cache_prefix="t", cache_empty=False)
        assert route.call_count == 1


# ===========================================================================
# shared_mobility
# ===========================================================================


def _vehicle(vid, lon, lat, available=True, vtype="E-Bike"):
    return {
        "attributes": {
            "id": vid,
            "provider_name": "PubliBike",
            "vehicle_type": [vtype],
            "pickup_type": "station_based",
            "available": available,
        },
        "geometry": {"x": lon, "y": lat},
    }


class TestSharedMobility:
    @respx.mock
    async def test_find_nearby_happy_path(self, client):
        respx.get(f"{BASE_URL}/identify").respond(200, json=[_vehicle("v1", 8.54, 47.37), _vehicle("v2", 8.55, 47.38)])
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37, radius_meters=500)
        assert result["count"] == 2
        assert result["by_type"] == {"E-Bike": 2}
        assert result["vehicles"][0]["provider"] == "PubliBike"

    @respx.mock
    async def test_find_nearby_only_available_filters(self, client):
        respx.get(f"{BASE_URL}/identify").respond(
            200, json=[_vehicle("v1", 8.54, 47.37, available=True), _vehicle("v2", 8.55, 47.38, available=False)]
        )
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37, only_available=True)
        assert result["count"] == 1

    @respx.mock
    async def test_find_nearby_malformed_response(self, client):
        """Ein unbekanntes Format ist ein Fehler, keine leere Trefferliste.

        Bis zum 3.11.2026 stand hier `count == 0` plus Hinweis. Ein Modell gibt
        die Null weiter und laesst den Hinweis liegen — «keine Fahrzeuge» von
        einer Quelle, die nur ihr Format geaendert hat.
        """
        respx.get(f"{BASE_URL}/identify").respond(200, json={"unexpected": "shape"})
        with pytest.raises(APIError) as fehler:
            await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert "unbekannten Format" in str(fehler.value)
        assert "dict statt Liste" in str(fehler.value)

    @respx.mock
    async def test_find_nearby_500_raises_apierror(self, client):
        respx.get(f"{BASE_URL}/identify").respond(503, text="down")
        with pytest.raises(APIError):
            await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)

    @respx.mock
    async def test_list_providers_happy_path(self, client):
        respx.get(f"{BASE_URL}/providers").respond(
            200,
            json=[
                {
                    "provider_id": "publibike",
                    "name": "PubliBike",
                    "vehicle_type": ["E-Bike", "Bike"],
                    "timezone": "Europe/Zurich",
                }
            ],
        )
        result = await shared_mobility.list_providers(client)
        assert result["count"] == 1
        assert result["providers"][0]["name"] == "PubliBike"
        assert "Bundesamt für Energie" in result["source"]


class TestLeereAntwort:
    """Ist eine leere Antwort eine Auskunft oder eine Stoerung?

    Am Endpunkt selbst nicht zu unterscheiden — gemessen am 3.11.2026: ein
    Unsinnswort, der Piz Bernina und ein unbekannter Fahrzeugtyp liefern alle
    `200 []`, byte-gleich mit der Stoerung vom 31.10. und 1.11.2026. Es
    entscheidet das Anbieterverzeichnis, das nie berechtigt leer ist. Das volle
    Verzeichnis hier ist die echte Aufzeichnung, nicht von Hand geschrieben.
    """

    @staticmethod
    def _verzeichnis() -> httpx.Response:
        return httpx.Response(200, text=fixture_text("sharing_providers_1.json"))

    @staticmethod
    def _ohne_warten(monkeypatch) -> None:
        async def _kein_schlaf(sekunden: float) -> None: ...

        monkeypatch.setattr(api_infrastructure, "_sleep", _kein_schlaf)

    @respx.mock
    async def test_leerer_umkreis_bei_vollem_verzeichnis_ist_eine_auskunft(self, client):
        respx.get(f"{BASE_URL}/identify").respond(200, json=[])
        respx.get(f"{BASE_URL}/providers").mock(return_value=self._verzeichnis())
        result = await shared_mobility.find_nearby_vehicles(client, longitude=9.9083, latitude=46.3822)
        anzahl = len(fixture_json("sharing_providers_1.json"))
        assert result["count"] == 0
        assert result["hint"].startswith("Keine Treffer. Geprüft:")
        assert f"{anzahl} Anbieter" in result["hint"]
        assert "Echtzeit" not in result["hint"], "der Echtzeit-Hinweis las sich wie eine Bestaetigung der Leere"

    @respx.mock
    async def test_leerer_umkreis_bei_leerem_verzeichnis_ist_eine_stoerung(self, client):
        """Der 31.10. und 1.11.2026: Der Server meldete «0 Fahrzeuge am Zuerich HB»."""
        respx.get(f"{BASE_URL}/identify").respond(200, json=[])
        respx.get(f"{BASE_URL}/providers").respond(200, json=[])
        with pytest.raises(APIError) as fehler:
            await shared_mobility.find_nearby_vehicles(client, longitude=8.5402, latitude=47.3782)
        assert "Störung" in str(fehler.value)
        assert "rate limit" not in str(fehler.value).lower(), "sonst stuft upstream_error es als Rate Limit ein"

    @respx.mock
    async def test_ein_gefuelltes_ergebnis_fragt_das_verzeichnis_nicht(self, client):
        """Die Pruefung kostet im Normalfall nichts — auch nichts am Tuersteher."""
        respx.get(f"{BASE_URL}/identify").respond(200, json=[_vehicle("v1", 8.54, 47.37)])
        verzeichnis = respx.get(f"{BASE_URL}/providers").mock(return_value=self._verzeichnis())
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert verzeichnis.call_count == 0
        assert result["hint"].startswith("Ergebnisse zeigen Echtzeit")

    @respx.mock
    async def test_nur_belegte_fahrzeuge_sind_eine_auskunft_ohne_pruefung(self, client):
        """Geprueft wird die rohe Antwort: gemeldet, aber nicht frei, hat die Quelle geliefert."""
        respx.get(f"{BASE_URL}/identify").respond(200, json=[_vehicle("v1", 8.54, 47.37, available=False)])
        verzeichnis = respx.get(f"{BASE_URL}/providers").mock(return_value=self._verzeichnis())
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37, only_available=True)
        assert result["count"] == 0
        assert verzeichnis.call_count == 0
        assert result["hint"].startswith("Ergebnisse zeigen Echtzeit")

    @respx.mock
    async def test_ist_das_verzeichnis_nicht_erreichbar_bleibt_die_leere_unbestaetigt(self, monkeypatch, client):
        """Nicht pruefbar ist nicht gestoert — aber auch keine bestaetigte Leere."""
        self._ohne_warten(monkeypatch)
        respx.get(f"{BASE_URL}/identify").respond(200, json=[])
        respx.get(f"{BASE_URL}/providers").respond(503, text="down")
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert result["count"] == 0
        assert "unbestätigt" in result["hint"]
        assert "503" in result["hint"]

    @respx.mock
    async def test_ein_unlesbares_verzeichnis_bringt_keinen_rohtext_ins_ergebnis(self, client):
        """Der Hinweis steht in einem Erfolg, der ans Modell geht — Rohtext gehoert nicht hinein."""
        respx.get(f"{BASE_URL}/identify").respond(200, json=[])
        respx.get(f"{BASE_URL}/providers").respond(200, text="<html>Wartung</html>")
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert "unbestätigt" in result["hint"]
        assert "Wartung" not in result["hint"] and "Expecting value" not in result["hint"], result["hint"]

    @respx.mock
    async def test_ein_altes_volles_verzeichnis_verdeckt_keine_stoerung(self, client):
        """`list_providers` cacht eine Stunde. Die Pruefung darf davon nicht leben.

        Ein Verzeichnis, das vor 59 Minuten voll war, sagt nichts darueber, ob
        die Quelle jetzt liefert.
        """
        verzeichnis = respx.get(f"{BASE_URL}/providers").mock(
            side_effect=[self._verzeichnis(), httpx.Response(200, json=[])]
        )
        respx.get(f"{BASE_URL}/identify").respond(200, json=[])
        await shared_mobility.list_providers(client)  # Stundencache: voll
        with pytest.raises(APIError):
            await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert verzeichnis.call_count == 2

    @respx.mock
    async def test_zwei_leere_antworten_fragen_das_verzeichnis_einmal(self, client):
        """Ein volles Verzeichnis haelt eine Minute — die Pruefung kostet hoechstens eine Abfrage je Minute."""
        respx.get(f"{BASE_URL}/find").respond(200, json=[])
        verzeichnis = respx.get(f"{BASE_URL}/providers").mock(return_value=self._verzeichnis())
        await shared_mobility.search_stations(client, search_text="zzqx")
        await shared_mobility.search_stations(client, search_text="yyqx")
        assert verzeichnis.call_count == 1

    @respx.mock
    async def test_eine_leere_suche_bei_vollem_verzeichnis_ist_eine_auskunft(self, client):
        respx.get(f"{BASE_URL}/find").respond(200, json=[])
        respx.get(f"{BASE_URL}/providers").mock(return_value=self._verzeichnis())
        result = await shared_mobility.search_stations(client, search_text="zzqxgibtesnicht")
        assert result["count"] == 0
        assert result["hint"].startswith("Keine Treffer. Geprüft:")

    @respx.mock
    async def test_eine_gefuellte_suche_traegt_keinen_hinweis(self, client):
        respx.get(f"{BASE_URL}/find").respond(200, json=[_vehicle("s1", 8.54, 47.37)])
        verzeichnis = respx.get(f"{BASE_URL}/providers").mock(return_value=self._verzeichnis())
        result = await shared_mobility.search_stations(client, search_text="Bahnhof")
        assert "hint" not in result
        assert verzeichnis.call_count == 0

    @respx.mock
    async def test_eine_leere_suche_bei_leerem_verzeichnis_ist_eine_stoerung(self, client):
        respx.get(f"{BASE_URL}/find").respond(200, json=[])
        respx.get(f"{BASE_URL}/providers").respond(200, json=[])
        with pytest.raises(APIError) as fehler:
            await shared_mobility.search_stations(client, search_text="Bahnhof")
        assert "Störung" in str(fehler.value)

    @respx.mock
    async def test_ein_leeres_verzeichnis_ist_keine_anbieterliste(self, client):
        """Der Server meldete «0 Anbieter, Quelle BFE» — belegt und falsch."""
        respx.get(f"{BASE_URL}/providers").respond(200, json=[])
        with pytest.raises(APIError) as fehler:
            await shared_mobility.list_providers(client)
        assert "Störung" in str(fehler.value)

    @respx.mock
    async def test_ein_leeres_verzeichnis_bleibt_nicht_im_cache(self, client):
        """Sonst meldete der Server noch eine Stunde Stoerung, wenn die Quelle laengst wieder liefert."""
        verzeichnis = respx.get(f"{BASE_URL}/providers").mock(
            side_effect=[httpx.Response(200, json=[]), self._verzeichnis()]
        )
        with pytest.raises(APIError):
            await shared_mobility.list_providers(client)
        result = await shared_mobility.list_providers(client)
        assert result["count"] == len(fixture_json("sharing_providers_1.json"))
        assert verzeichnis.call_count == 2

    @respx.mock
    @pytest.mark.parametrize(
        ("endpunkt", "aufruf"),
        [
            ("find", lambda c: shared_mobility.search_stations(c, search_text="Bahnhof")),
            ("providers", lambda c: shared_mobility.list_providers(c)),
        ],
    )
    async def test_ein_unbekanntes_format_ist_ein_fehler(self, client, endpunkt, aufruf):
        """Bis zum 3.11.2026 wurde daraus still `count: 0` — wie ein leerer Ort."""
        respx.get(f"{BASE_URL}/{endpunkt}").respond(200, json={"unexpected": "shape"})
        with pytest.raises(APIError) as fehler:
            await aufruf(client)
        assert "unbekannten Format" in str(fehler.value)


class TestUmkreissucheJeTyp:
    """Der Ausweg, wenn die Quelle an der Umkreissuche ohne Fahrzeugtyp scheitert.

    Gemessen am 4.10.2026: `/identify` ohne `vehicle_type` gab landesweit HTTP
    500, mit jedem einzelnen Typ 200. Die Stubs hier bilden genau das nach —
    die Form der 200er belegt die Aufzeichnung in `tests/fixtures/`.
    """

    @staticmethod
    def _ohne_warten(monkeypatch) -> None:
        async def _kein_schlaf(sekunden: float) -> None: ...

        monkeypatch.setattr(api_infrastructure, "_sleep", _kein_schlaf)

    @staticmethod
    def _quelle(je_typ: dict[str, list], ohne_typ: int = 500, gescheitert: frozenset[str] = frozenset()):
        """Antwortet wie die Quelle am 4.10.2026; schreibt die Filter mit."""
        gefragt: list[list[str]] = []

        def antwort(request: httpx.Request) -> httpx.Response:
            filters = request.url.params.get_list("filters")
            gefragt.append(filters)
            typ = next((f.split("=", 1)[1] for f in filters if ".vehicle_type=" in f), None)
            if typ is None:
                if ohne_typ == 200:
                    return httpx.Response(200, json=[_vehicle("ganz", 8.54, 47.37)])
                return httpx.Response(ohne_typ, text="Internal Server Error")
            if typ in gescheitert:
                return httpx.Response(500, text="Internal Server Error")
            return httpx.Response(200, json=je_typ.get(typ, []))

        respx.get(f"{BASE_URL}/identify").mock(side_effect=antwort)
        # Bleibt die Zusammensetzung leer, fragt der Server das Verzeichnis, ob
        # die Leere eine Auskunft ist. Ohne diese Route lief das in einen
        # ungemockten Aufruf, dessen respx-Fehler still im Hinweis verschwand.
        respx.get(f"{BASE_URL}/providers").respond(200, text=fixture_text("sharing_providers_1.json"))
        return gefragt

    @respx.mock
    async def test_ein_500_ohne_typ_wird_je_typ_beantwortet(self, monkeypatch, client):
        self._ohne_warten(monkeypatch)
        gefragt = self._quelle(
            {
                "E-Bike": [_vehicle("eb", 8.5417, 47.3769, vtype="E-Bike")],
                "Car": [_vehicle("car", 8.5417, 47.3769, vtype="Car")],
            }
        )
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.5417, latitude=47.3769)
        assert {v["id"] for v in result["vehicles"]} == {"eb", "car"}
        assert result["count"] == 2
        abgefragte = [f[0].split("=", 1)[1] for f in gefragt if f]
        assert abgefragte == list(shared_mobility._EINZELN_ABFRAGBAR)
        assert "Other" not in abgefragte, "auf Other antwortet die Quelle mit 500"

    @respx.mock
    async def test_die_luecke_steht_im_ergebnis(self, monkeypatch, client):
        """Ein stilles Zusammensetzen saehe aus wie die ganze Antwort."""
        self._ohne_warten(monkeypatch)
        self._quelle({"Bike": [_vehicle("b", 8.54, 47.37, vtype="Bike")]})
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert result["completeness"]["complete"] is False
        assert result["completeness"]["not_queryable_vehicle_types"] == ["Other"]
        assert result["hint"].startswith("UNVOLLSTÄNDIG")

    @respx.mock
    async def test_eine_station_unter_zwei_typen_zaehlt_einmal(self, monkeypatch, client):
        self._ohne_warten(monkeypatch)
        station = _vehicle("velospot:1", 8.54, 47.37, vtype="E-Bike")
        self._quelle({"E-Bike": [station], "Bike": [station]})
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert [v["id"] for v in result["vehicles"]] == ["velospot:1"]

    @respx.mock
    async def test_das_naechste_steht_vorn(self, monkeypatch, client):
        """Hintereinander gehaengt zeigte `[:50]` nur die ersten Typen."""
        self._ohne_warten(monkeypatch)
        fern = [_vehicle(f"bike{i}", 8.60, 47.40, vtype="Bike") for i in range(60)]
        nah = _vehicle("nah", 8.5417, 47.3769, vtype="Car")
        self._quelle({"Bike": fern, "Car": [nah]})
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.5417, latitude=47.3769)
        assert result["vehicles"][0]["id"] == "nah"
        assert result["count"] == 61 and len(result["vehicles"]) == 50

    @respx.mock
    async def test_der_abholtyp_geht_in_jede_teilabfrage_mit(self, monkeypatch, client):
        """`pickup_type=free_floating` allein gab am 4.10.2026 ebenfalls 500."""
        self._ohne_warten(monkeypatch)
        gefragt = self._quelle({})
        await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37, pickup_type="free_floating")
        teilabfragen = [f for f in gefragt if any(".vehicle_type=" in x for x in f)]
        assert teilabfragen
        assert all("ch.bfe.sharedmobility.pickup_type=free_floating" in f for f in teilabfragen)

    @respx.mock
    async def test_ein_gescheiterter_typ_wird_genannt(self, monkeypatch, client):
        self._ohne_warten(monkeypatch)
        self._quelle({"Bike": [_vehicle("b", 8.54, 47.37, vtype="Bike")]}, gescheitert=frozenset({"Car"}))
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert "Car" in result["completeness"]["failed_vehicle_types"]
        assert "Other, Car." in result["hint"], "der Hinweis muss jeden fehlenden Typ nennen"
        assert "Car" not in result["completeness"]["queried_vehicle_types"]
        assert [v["id"] for v in result["vehicles"]] == ["b"]

    @respx.mock
    async def test_traegt_kein_typ_bleibt_es_bei_der_absage(self, monkeypatch, client):
        self._ohne_warten(monkeypatch)
        self._quelle({}, gescheitert=frozenset(shared_mobility._EINZELN_ABFRAGBAR))
        with pytest.raises(APIError) as fehler:
            await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert fehler.value.status_code == 500

    @respx.mock
    async def test_mit_typ_gibt_es_keinen_ausweg(self, monkeypatch, client):
        """Wer einen Typ nennt, hat schon die kleinste Abfrage — ein 500 bleibt ein 500."""
        self._ohne_warten(monkeypatch)
        route = respx.get(f"{BASE_URL}/identify").respond(500, text="Internal Server Error")
        with pytest.raises(APIError):
            await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37, vehicle_type="E-Bike")
        assert route.call_count == api_infrastructure.MAX_TRANSIENT_RETRIES + 1

    @respx.mock
    async def test_ein_503_loest_keine_acht_weiteren_abfragen_aus(self, monkeypatch, client):
        """Eine Quelle, die gerade nicht da ist, wird nicht weiter bedraengt."""
        self._ohne_warten(monkeypatch)
        gefragt = self._quelle({}, ohne_typ=503)
        with pytest.raises(APIError) as fehler:
            await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert fehler.value.status_code == 503
        assert all(not f for f in gefragt), gefragt

    @respx.mock
    async def test_traegt_die_abfrage_ohne_typ_wird_nichts_zusammengesetzt(self, monkeypatch, client):
        self._ohne_warten(monkeypatch)
        gefragt = self._quelle({}, ohne_typ=200)
        result = await shared_mobility.find_nearby_vehicles(client, longitude=8.54, latitude=47.37)
        assert "completeness" not in result
        assert [v["id"] for v in result["vehicles"]] == ["ganz"]
        assert gefragt == [[]]

    def test_die_beschreibung_nennt_genau_die_abfragbaren_typen(self):
        """Bis 4.10.2026 nannte sie «Bicycle» — darauf antwortet die Quelle still mit `[]`."""
        from swiss_road_mobility_mcp.server import FindSharingInput

        text = FindSharingInput.model_fields["vehicle_type"].description
        genannt = text.split(":", 1)[1].split(".", 1)[0]
        assert [t.strip() for t in genannt.split(",")] == list(shared_mobility._EINZELN_ABFRAGBAR)


class TestHaltepunktAchsen:
    """transport.opendata.ch: `x` ist der Breitengrad, `y` der Laengengrad.

    In der Anfrage wie in der Antwort (docs.html: «x Latitude», «y Longitude»).
    Bis 14.10.2026 nahm der Code das Umgekehrte an; seit dem 6.10.2026 lieferte
    die Quelle fuer Zuerich HB deshalb «Ancona», 4971 km entfernt. Die Form der
    Antwort hier ist die der Aufzeichnung — eine Adresse ohne `id` zuoberst.
    """

    ZH = (47.3769, 8.5417)

    @staticmethod
    def _antwort(*eintraege):
        return httpx.Response(200, json={"stations": list(eintraege)})

    @staticmethod
    def _adresse(x=None, y=None):
        return {"id": None, "name": "Bahnhofbrücke 1, Zürich", "coordinate": {"type": "WGS84", "x": x, "y": y}}

    @staticmethod
    def _halt(x, y, name="Zürich HB", sid="8503000"):
        return {"id": sid, "name": name, "coordinate": {"type": "WGS84", "x": x, "y": y}}

    @respx.mock
    async def test_die_anfrage_schickt_x_als_breitengrad(self):
        route = respx.get(multimodal.LOCATIONS_URL).mock(return_value=self._antwort(self._halt(47.378176, 8.540212)))
        await multimodal._find_nearest_station(*self.ZH)
        params = route.calls.last.request.url.params
        assert float(params["x"]) == self.ZH[0]
        assert float(params["y"]) == self.ZH[1]

    @respx.mock
    async def test_die_antwort_liest_x_als_breitengrad(self):
        respx.get(multimodal.LOCATIONS_URL).mock(return_value=self._antwort(self._halt(47.378176, 8.540212)))
        result = await multimodal._find_nearest_station(*self.ZH)
        assert result["latitude"] == 47.378176
        assert result["longitude"] == 8.540212
        assert result["distance_from_search_km"] < 1.0

    @respx.mock
    async def test_eine_adresse_zuoberst_wird_uebergangen(self):
        """`type=station` wirkt nur mit `query` — bei Koordinaten kommen Adressen mit."""
        respx.get(multimodal.LOCATIONS_URL).mock(
            return_value=self._antwort(self._adresse(), self._adresse(47.3768, 8.5420), self._halt(47.378176, 8.540212))
        )
        result = await multimodal._find_nearest_station(*self.ZH)
        assert result is not None, "die Adresse ohne Koordinaten hat den Haltepunkt verdeckt"
        assert result["id"] == "8503000"

    @respx.mock
    async def test_nur_adressen_ergeben_keinen_haltepunkt(self):
        respx.get(multimodal.LOCATIONS_URL).mock(return_value=self._antwort(self._adresse(47.3768, 8.5420)))
        assert await multimodal._find_nearest_station(*self.ZH) is None

    @respx.mock
    async def test_die_namenssuche_liest_x_als_breitengrad(self):
        respx.get(multimodal.LOCATIONS_URL).mock(
            return_value=self._antwort(self._halt(46.948823, 7.439123, name="Bern", sid="8507000"))
        )
        [bern] = await multimodal._find_stations_by_name("Bern", limit=1)
        assert (bern["latitude"], bern["longitude"]) == (46.948823, 7.439123)


class TestReisezeit:
    """transport.opendata.ch schreibt `duration` als «00d01:11:00».

    Die Werte unten sind die gemessenen vom 14.10.2026 (Zuerich–Bern,
    Zuerich–Genf, Basel–Lugano). Bis dahin erwartete der Parser «HH:MM:SS»
    und setzte jede Reisezeit auf 0.
    """

    @pytest.mark.parametrize(
        ("roh", "minuten"),
        [("00d01:11:00", 71), ("00d01:14:00", 74), ("00d02:51:00", 171), ("00d03:21:00", 201)],
    )
    def test_die_form_der_quelle(self, roh, minuten):
        assert multimodal._dauer_in_sekunden(roh) == minuten * 60

    def test_der_tagesteil_zaehlt(self):
        assert multimodal._dauer_in_sekunden("01d00:05:00") == (24 * 60 + 5) * 60

    def test_ohne_tagesteil_traegt_es_auch(self):
        assert multimodal._dauer_in_sekunden("01:11:00") == 71 * 60

    def test_ganze_sekunden_bleiben_sekunden(self):
        assert multimodal._dauer_in_sekunden(4260) == 4260

    @pytest.mark.parametrize("roh", [None, "", "abc", "1:2:3", True, 71.5])
    def test_unlesbar_ist_unbekannt_nicht_null(self, roh):
        """«0 min» waere eine Auskunft — und eine falsche."""
        assert multimodal._dauer_in_sekunden(roh) is None

    @respx.mock
    async def test_die_verbindung_traegt_die_dauer_in_minuten(self):
        respx.get(multimodal.CONNECTIONS_URL).respond(
            200,
            json={
                "connections": [
                    {
                        "from": {"departure": "2026-10-14T07:44:00+0200"},
                        "to": {"arrival": "2026-10-14T08:58:00+0200"},
                        "duration": "00d01:14:00",
                        "transfers": 0,
                        "sections": [{"walk": {"duration": 1020}, "journey": None}],
                    }
                ]
            },
        )
        [verbindung] = await multimodal._get_connections("Zürich HB", "Bern", limit=1)
        assert verbindung["duration_min"] == 74
        assert verbindung["sections"][0]["duration_min"] == 17

    @staticmethod
    def _plan_ohne_netz(monkeypatch, verbindungen):
        from swiss_road_mobility_mcp import park_rail

        async def halt(*a, **kw):
            return {"id": "8503000", "name": "Zürich HB", "distance_from_search_km": 0.2}

        async def leer(*a, **kw):
            return {"facilities": [], "vehicles": []}

        async def ov(*a, **kw):
            return verbindungen

        monkeypatch.setattr(multimodal, "_find_nearest_station", halt)
        monkeypatch.setattr(multimodal, "_get_connections", ov)
        monkeypatch.setattr(park_rail, "find_nearby_park_rail", leer)
        monkeypatch.setattr(shared_mobility, "find_nearby_vehicles", leer)

    @pytest.mark.parametrize(("minuten", "erwartet"), [(74, "Dauer 74 min"), (None, "Dauer unbekannt")])
    async def test_der_reiseplan_nennt_die_dauer(self, monkeypatch, minuten, erwartet):
        verbindung = {"departure": "07:44", "arrival": "08:58", "duration_min": minuten, "transfers": 0}
        self._plan_ohne_netz(monkeypatch, [verbindung])
        plan = await multimodal.plan_multimodal_trip(47.3769, 8.5417, "Bern")
        texte = [schritt["description"] for schritt in plan["plan_steps"] if schritt["mode"] == "public_transport"]
        assert texte and erwartet in texte[0], texte
        assert "Dauer None" not in texte[0]


# ===========================================================================
# ev_charging
# ===========================================================================


def _ocpi(daten, status_code=1000):
    return {"data": daten, "status_code": status_code, "status_message": "Success", "timestamp": "2026-12-21T08:00:00Z"}


def _evse(uid, status="AVAILABLE", kw=22000, norm="IEC_62196_T2"):
    return {
        "uid": uid,
        "evse_id": f"CH*TST*E{uid}",
        "status": status,
        "connectors": [
            {"id": "1", "standard": norm, "format": "SOCKET", "power_type": "AC_3_PHASE", "max_electric_power": kw}
        ],
    }


def _standort(lid, lat, lon, evses):
    return {
        "country_code": "CH",
        "party_id": "TST",
        "id": lid,
        "publish": True,
        "name": f"Station {lid}",
        "address": "Bahnhofplatz 1",
        "postal_code": "8001",
        "city": "Zürich",
        "coordinates": {"latitude": str(lat), "longitude": str(lon)},
        "operator": {"name": "Test AG"},
        "opening_times": {"twentyfourseven": True},
        "evses": evses,
    }


def _status(lid, uid, status, wann="2026-12-21T07:00:00Z"):
    return {
        "country_code": "CH",
        "party_id": "TST",
        "location_id": lid,
        "evse_uid": uid,
        "status": status,
        "last_updated": wann,
    }


class TestEvCharging:
    @respx.mock
    async def test_find_nearby_chargers_distance_and_status(self, client):
        respx.get(ev_charging.LOCATIONS_URL).respond(
            200,
            json=_ocpi(
                [
                    _standort("near", 47.3769, 8.5417, [_evse("1", status="OUTOFORDER")]),
                    _standort("far", 46.2044, 6.1432, [_evse("2")]),  # Genf
                ]
            ),
        )
        respx.get(ev_charging.STATUS_URL).respond(200, json=_ocpi([_status("near", "1", "AVAILABLE")]))
        result = await ev_charging.find_nearby_chargers(
            client, longitude=8.5417, latitude=47.3769, radius_km=2.0, include_details=False
        )
        ids = [s["id"] for s in result["stations"]]
        assert ids == ["CH/TST/near"]
        assert "warning" not in result
        # Der Echtzeit-Status gilt, nicht der Anfangsstand im Standort.
        near = result["stations"][0]
        assert near["status"] == "Available"
        assert (near["available_points"], near["total_points"]) == (1, 1)

    @respx.mock
    async def test_der_standort_status_gilt_nur_ohne_echtzeit_eintrag(self, client):
        """Ein Ladepunkt ohne Statuseintrag behaelt den Stand der Stammdaten — ausgewiesen."""
        respx.get(ev_charging.LOCATIONS_URL).respond(
            200,
            json=_ocpi([_standort("a", 47.37, 8.54, [_evse("1", status="CHARGING"), _evse("2", status="CHARGING")])]),
        )
        respx.get(ev_charging.STATUS_URL).respond(200, json=_ocpi([_status("a", "1", "AVAILABLE")]))
        result = await ev_charging.find_nearby_chargers(client, longitude=8.54, latitude=47.37, include_details=True)
        punkte = {p["evse_id"]: p for p in result["stations"][0]["charging_points"]}
        assert punkte["CH*TST*E1"]["status"] == "Available" and punkte["CH*TST*E1"]["status_live"] is True
        assert punkte["CH*TST*E2"]["status"] == "Occupied" and punkte["CH*TST*E2"]["status_live"] is False

    @respx.mock
    async def test_details_kommen_aus_den_standortdaten(self, client):
        respx.get(ev_charging.LOCATIONS_URL).respond(
            200,
            json=_ocpi(
                [
                    _standort(
                        "a",
                        47.37,
                        8.54,
                        [_evse("1", kw=150000, norm="IEC_62196_T2_COMBO"), _evse("2", kw=22000)],
                    )
                ]
            ),
        )
        respx.get(ev_charging.STATUS_URL).respond(200, json=_ocpi([]))
        result = await ev_charging.find_nearby_chargers(client, longitude=8.54, latitude=47.37, include_details=True)
        station = result["stations"][0]
        assert station["operator"] == "Test AG"
        assert station["address"] == "Bahnhofplatz 1, 8001 Zürich"
        assert station["plugs"] == ["CCS (Combo 2) (Steckdose)", "Typ 2 (Steckdose)"]
        assert station["charging_power"] == ["150 kW (AC)", "22 kW (AC)"]
        assert station["is_open_24h"] is True

    @respx.mock
    async def test_abgebaute_ladepunkte_zaehlen_nicht(self, client):
        respx.get(ev_charging.LOCATIONS_URL).respond(
            200,
            json=_ocpi(
                [
                    _standort("a", 47.37, 8.54, [_evse("1"), _evse("2", status="REMOVED")]),
                    _standort("weg", 47.37, 8.54, [_evse("3", status="REMOVED")]),
                ]
            ),
        )
        respx.get(ev_charging.STATUS_URL).respond(200, json=_ocpi([_status("a", "1", "AVAILABLE")]))
        result = await ev_charging.find_nearby_chargers(client, longitude=8.54, latitude=47.37, include_details=False)
        assert [s["id"] for s in result["stations"]] == ["CH/TST/a"]
        assert result["stations"][0]["total_points"] == 1
        gesamt = await ev_charging.get_charger_status(client)
        assert gesamt["total_charging_points"] == 1

    @respx.mock
    async def test_die_standorte_folgen_dem_link_kopf(self, client):
        """Weitergeblaettert wird, solange die Quelle eine naechste Seite nennt."""
        zweite = f"{ev_charging.LOCATIONS_URL}?offset=1000&limit=1000"
        route = respx.get(ev_charging.LOCATIONS_URL).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json=_ocpi([_standort("a", 47.37, 8.54, [_evse("1")])]),
                    headers={"Link": f'<{zweite}>; rel="next"'},
                ),
                # Kuerzer als `limit`, und trotzdem nicht die letzte Seite:
                # entscheidend ist der Kopf, nicht die Laenge.
                httpx.Response(
                    200,
                    json=_ocpi([_standort("b", 47.37, 8.54, [_evse("2")])]),
                    headers={"Link": f'<{ev_charging.LOCATIONS_URL}?offset=2000&limit=1000>; rel="next"'},
                ),
                httpx.Response(200, json=_ocpi([_standort("c", 47.37, 8.54, [_evse("3")])])),
            ]
        )
        respx.get(ev_charging.STATUS_URL).respond(200, json=_ocpi([]))
        result = await ev_charging.find_nearby_chargers(client, longitude=8.54, latitude=47.37, include_details=False)
        assert sorted(s["id"] for s in result["stations"]) == ["CH/TST/a", "CH/TST/b", "CH/TST/c"]
        assert route.call_count == 3
        assert str(route.calls[1].request.url) == zweite

    @respx.mock
    async def test_der_status_wird_ab_dem_letzten_eintrag_weitergefragt(self, client, monkeypatch):
        """Volle Seite → ab ihrem letzten Zeitpunkt weiter; Doppelte zaehlen einmal."""
        monkeypatch.setattr(ev_charging, "STATUS_LIMIT", 2)
        respx.get(ev_charging.LOCATIONS_URL).respond(
            200, json=_ocpi([_standort("a", 47.37, 8.54, [_evse("1"), _evse("2"), _evse("3")])])
        )
        weiter = respx.get(ev_charging.STATUS_URL, params={"date_from": "2026-12-21T07:02:00Z"}).respond(
            200, json=_ocpi([_status("a", "2", "AVAILABLE", "2026-12-21T07:02:00Z"), _status("a", "3", "CHARGING")])
        )
        respx.get(ev_charging.STATUS_URL, params={"date_from": ev_charging.STATUS_SEIT}).respond(
            200,
            json=_ocpi(
                [
                    _status("a", "1", "AVAILABLE", "2026-12-21T07:01:00Z"),
                    _status("a", "2", "CHARGING", "2026-12-21T07:02:00Z"),
                ]
            ),
        )
        gesamt = await ev_charging.get_charger_status(client)
        assert weiter.called
        assert gesamt["total_charging_points"] == 3
        assert gesamt["points_with_live_status"] == 3
        assert gesamt["status_distribution"] == {"🟢 Frei": 2, "🔴 Besetzt": 1}

    @respx.mock
    async def test_get_charger_status_overall_statistics(self, client):
        respx.get(ev_charging.LOCATIONS_URL).respond(
            200, json=_ocpi([_standort("a", 47.37, 8.54, [_evse("1"), _evse("2"), _evse("3")])])
        )
        respx.get(ev_charging.STATUS_URL).respond(
            200,
            json=_ocpi([_status("a", "1", "AVAILABLE"), _status("a", "2", "CHARGING"), _status("a", "3", "AVAILABLE")]),
        )
        result = await ev_charging.get_charger_status(client, station_ids=None)
        assert result["total_charging_points"] == 3
        assert result["points_with_live_status"] == 3
        assert sum(result["status_distribution"].values()) == 3

    @respx.mock
    async def test_get_charger_status_nach_standort_und_ladepunkt(self, client):
        respx.get(ev_charging.LOCATIONS_URL).respond(
            200, json=_ocpi([_standort("a", 47.37, 8.54, [_evse("1"), _evse("2")])])
        )
        respx.get(ev_charging.STATUS_URL).respond(
            200, json=_ocpi([_status("a", "1", "CHARGING"), _status("a", "2", "AVAILABLE")])
        )
        result = await ev_charging.get_charger_status(client, station_ids=["CH/TST/a", "CH*TST*E1", "gibts-nicht"])
        stationen = result["stations"]
        assert stationen["CH/TST/a"]["status"] == "Available"
        assert (stationen["CH/TST/a"]["available_points"], stationen["CH/TST/a"]["total_points"]) == (1, 2)
        assert stationen["CH*TST*E1"]["status"] == "Occupied"
        assert stationen["gibts-nicht"]["status"] == "Not found"

    @respx.mock
    async def test_load_stations_empty_raises(self, client):
        """Leer ist bei dieser Quelle keine Auskunft — der Zustand vom 18.12.2026."""
        respx.get(ev_charging.LOCATIONS_URL).respond(200, json=_ocpi([]))
        respx.get(ev_charging.STATUS_URL).respond(200, json=_ocpi([]))
        with pytest.raises(APIError, match="Störung"):
            await ev_charging.find_nearby_chargers(client, longitude=8.54, latitude=47.37, include_details=False)

    @respx.mock
    async def test_ein_ocpi_fehlercode_ist_eine_absage(self, client):
        """HTTP 200 mit `status_code` 2001 ist kein Erfolg — die Begruendung kommt mit."""
        respx.get(ev_charging.LOCATIONS_URL).respond(
            200, json={"data": None, "status_code": 2001, "status_message": "limit must be between 1 and 1000"}
        )
        with pytest.raises(APIError, match="2001.*limit must be"):
            await ev_charging.find_nearby_chargers(client, longitude=8.54, latitude=47.37, include_details=False)

    @respx.mock
    async def test_ohne_echtzeit_status_steht_eine_warnung_da(self, client, monkeypatch):
        """Die Statusabfrage faellt aus: Standorte bleiben, aber mit Hinweis statt still."""

        async def _kein_schlaf(sekunden: float) -> None: ...

        monkeypatch.setattr(api_infrastructure, "_sleep", _kein_schlaf)
        respx.get(ev_charging.LOCATIONS_URL).respond(
            200, json=_ocpi([_standort("a", 47.37, 8.54, [_evse("1", status="AVAILABLE")])])
        )
        respx.get(ev_charging.STATUS_URL).respond(503)
        result = await ev_charging.find_nearby_chargers(client, longitude=8.54, latitude=47.37, include_details=False)
        assert result["total_found"] == 1
        assert "Stammdaten" in result["warning"]
        gesamt = await ev_charging.get_charger_status(client)
        assert gesamt["points_with_live_status"] == 0
        assert "Stammdaten" in gesamt["warning"]


# ===========================================================================
# geo_admin (uses per-call httpx.AsyncClient — respx intercepts globally)
# ===========================================================================


class TestGeoAdmin:
    @respx.mock
    async def test_geocode_address_happy_path(self):
        respx.get(geo_admin.SEARCH_URL).respond(
            200,
            json={
                "results": [
                    {
                        "attrs": {
                            "label": "<b>Bahnhofstrasse 1</b> 8001 Zürich",
                            "lat": 47.3769,
                            "lon": 8.5417,
                            "featureId": "123",
                            "detail": "x",
                        }
                    }
                ]
            },
        )
        result = await geo_admin.geocode_address("Bahnhofstrasse 1 Zürich")
        assert result["found"] == 1
        hit = result["results"][0]
        assert hit["latitude"] == 47.3769 and hit["longitude"] == 8.5417
        assert "<b>" not in hit["address"]  # label HTML cleaned

    @respx.mock
    async def test_geocode_address_empty(self):
        respx.get(geo_admin.SEARCH_URL).respond(200, json={"results": []})
        result = await geo_admin.geocode_address("Nonexistent Place 9999")
        assert result["found"] == 0
        assert result["results"] == []


# ===========================================================================
# Das Rate-Limit-Tor
#
# Bis hierher pruefte `test_rate_limiter_blocks_after_max` den Tuersteher als
# Objekt — `can_proceed()` und `wait_time()` —, nie aber, was der Client damit
# macht. Eine Messung zeigte die Zeilen des Tors in `get_json` als ungedeckt:
# **beide** Zweige der Entscheidung «warten oder absagen». Schreibbar waren sie
# vorher auch nicht, ausser durch echtes Warten: das Warten hatte keinen Namen,
# den ein Test uebernehmen kann, sondern lag direkt auf `asyncio.sleep`.
# ===========================================================================


class TestRateLimitTor:
    # Ein allow-gelisteter Host: der Egress-Guard (SEC-004) laesst nur die
    # echten Upstreams durch, und das gilt auch unter respx — der Guard haengt
    # als Request-Hook am Client, nicht am Transport.
    TOR_URL = f"{BASE_URL}/providers"

    @staticmethod
    def _erschoepft(client: MobilityHTTPClient, *, wartezeit: float) -> None:
        """Meldet den Limiter als voll, mit genau der gewuenschten Wartezeit.

        Nicht ueber echte Zeitstempel: die haengen an `time.monotonic()`, und
        die einzufrieren hiesse, die Uhr der Event-Loop anzuhalten.
        """
        limiter = RateLimiter(max_requests=1, window_seconds=60)
        limiter.can_proceed = lambda: False
        limiter.wait_time = lambda: wartezeit
        client.register_limiter("test", limiter)

    @respx.mock
    async def test_ein_kurzes_warten_wird_abgewartet_und_die_anfrage_geht_raus(self, monkeypatch):
        """Unter der Grenze wartet der Client und fragt dann doch."""
        geschlafen: list[float] = []

        async def _kein_schlaf(sekunden: float) -> None:
            geschlafen.append(sekunden)

        monkeypatch.setattr(api_infrastructure, "_sleep", _kein_schlaf)
        route = respx.get(self.TOR_URL).respond(200, json={"ok": True})
        client = MobilityHTTPClient()
        self._erschoepft(client, wartezeit=api_infrastructure.MAX_RATE_LIMIT_WAIT - 1)

        ergebnis = await client.get_json(self.TOR_URL, limiter_name="test", use_cache=False)

        assert ergebnis == {"ok": True}
        assert route.call_count == 1, "nach dem Warten muss die Anfrage rausgehen"
        assert geschlafen == [api_infrastructure.MAX_RATE_LIMIT_WAIT - 1], (
            f"gewartet wurde {geschlafen}, nicht die vom Limiter genannte Zeit"
        )

    @respx.mock
    async def test_ein_langes_warten_wird_abgesagt_ohne_zu_warten(self, monkeypatch):
        """Ueber der Grenze wird abgesagt — und zwar *bevor* gewartet wird.

        Erst warten und dann absagen waere das Schlechteste aus beidem: der
        Anrufer haelt still, und am Ende bekommt er trotzdem einen Fehler.
        """
        geschlafen: list[float] = []

        async def _kein_schlaf(sekunden: float) -> None:
            geschlafen.append(sekunden)

        monkeypatch.setattr(api_infrastructure, "_sleep", _kein_schlaf)
        route = respx.get(self.TOR_URL).respond(200, json={"ok": True})
        client = MobilityHTTPClient()
        self._erschoepft(client, wartezeit=api_infrastructure.MAX_RATE_LIMIT_WAIT + 1)

        with pytest.raises(APIError) as fehler:
            await client.get_json(self.TOR_URL, limiter_name="test", use_cache=False)

        assert "Rate Limit" in str(fehler.value)
        assert geschlafen == [], "abgesagt wurde erst nach dem Warten"
        assert route.call_count == 0, "trotz Absage ging eine Anfrage raus"

    async def test_das_warten_traegt_einen_namen_dieses_moduls(self, monkeypatch):
        """Sonst liesse sich das Tor nur durch echtes Warten pruefen.

        `monkeypatch.setattr(api_infrastructure.asyncio, "sleep", ...)` loest
        `.asyncio` zum stdlib-Modul auf und ersetzt die Funktion im ganzen
        Prozess — httpx, respx, anyio und jeden anderen Test eingeschlossen.
        """
        import asyncio
        import inspect

        vorher = asyncio.sleep

        async def _nichts(_sekunden: float) -> None:
            return None

        monkeypatch.setattr(api_infrastructure, "_sleep", _nichts)
        assert api_infrastructure._sleep is _nichts, "die Naht wurde gar nicht uebernommen"
        assert asyncio.sleep is vorher, "asyncio.sleep wurde prozessweit ersetzt"

        # Das Tor sitzt in `_anfrage`, das `get_json` und `get_json_page` teilen.
        assert "self._anfrage(" in inspect.getsource(MobilityHTTPClient.get_json)
        assert "self._anfrage(" in inspect.getsource(MobilityHTTPClient.get_json_page)
        quelle = inspect.getsource(MobilityHTTPClient._anfrage)
        assert "await _sleep(" in quelle, "das Tor wartet nicht mehr ueber den Alias"
        assert "asyncio.sleep" not in quelle, "zurueck auf der stdlib-Funktion"


# ===========================================================================
# Der abgerissene Verbindungsaufbau
#
# Der naechtliche Live-Lauf vom 7.9.2026 (Run 96) war rot, weil ein einziger
# Aufbau zu data.geo.admin.ch mit `httpx.ConnectError` scheiterte. Die
# Positivkontrolle steckte im selben Lauf: drei weitere Tests luden dieselbe
# URL erfolgreich, und der Lauf der Folgenacht war wieder gruen. Die Quelle
# war also da — nur dieser eine Aufbau nicht.
#
# Ungeprueft war bis hierher die Unterscheidung, an der alles haengt: ob die
# Quelle *geantwortet* hat. Ein Statuscode ist eine Auskunft und wiederholt
# sich; ein abgerissener Aufbau ist keine. Die Tests unten fahren beide
# Richtungen, weil ein Retry, der auch ueber Statuscodes laeuft, dieselbe
# Absage dreimal einholt und die Quelle dafuer dreimal fragt.
# ===========================================================================


class TestVerbindungsabbruchWirdWiederholt:
    # Allow-gelistet (SEC-004) und zugleich der Host aus dem Vorfall.
    URL = "https://data.geo.admin.ch/ch.bfe.ladestellen-elektromobilitaet/data/x.json"

    @staticmethod
    def _ohne_warten(monkeypatch) -> list[float]:
        """Nimmt dem Backoff die Zeit ab und schreibt mit, wie lange er wollte.

        Ueber den Modul-Alias `_sleep`, nicht ueber `api_infrastructure.asyncio`:
        letzteres *ist* das stdlib-Modul und entschaerfte das Warten im ganzen
        Prozess.
        """
        geschlafen: list[float] = []

        async def _kein_schlaf(sekunden: float) -> None:
            geschlafen.append(sekunden)

        monkeypatch.setattr(api_infrastructure, "_sleep", _kein_schlaf)
        return geschlafen

    @respx.mock
    async def test_ein_abgerissener_aufbau_wird_wiederholt_und_die_daten_kommen(self, monkeypatch, client):
        """Der Fall vom 7.9.2026: erster Aufbau weg, zweiter traegt."""
        self._ohne_warten(monkeypatch)
        route = respx.get(self.URL).mock(
            side_effect=[httpx.ConnectError("kein Aufbau"), httpx.Response(200, json={"features": [1]})]
        )

        ergebnis = await client.get_json(self.URL, use_cache=False)

        assert ergebnis == {"features": [1]}
        assert route.call_count == 2, "der zweite Versuch fand gar nicht statt"

    @respx.mock
    async def test_nach_dem_letzten_versuch_wird_abgesagt(self, monkeypatch, client):
        """Wiederholt wird begrenzt — sonst haengt der Anrufer an einer toten Leitung."""
        self._ohne_warten(monkeypatch)
        route = respx.get(self.URL).mock(side_effect=httpx.ConnectError("kein Aufbau"))

        with pytest.raises(APIError) as fehler:
            await client.get_json(self.URL, use_cache=False)

        versuche = api_infrastructure.MAX_TRANSIENT_RETRIES + 1
        assert route.call_count == versuche, f"{route.call_count} Versuche statt {versuche}"
        assert str(versuche) in str(fehler.value), f"die Absage nennt die Zahl der Versuche nicht: {fehler.value}"

    @respx.mock
    async def test_die_pause_waechst_und_steht_vor_dem_versuch(self, monkeypatch, client):
        """Zwischen die Versuche gehoert Abstand, und nach den letzten keiner.

        Ein Backoff hinter dem letzten Fehlschlag liesse den Anrufer warten,
        ohne dass danach noch etwas passiert.
        """
        geschlafen = self._ohne_warten(monkeypatch)
        respx.get(self.URL).mock(side_effect=httpx.ConnectError("kein Aufbau"))

        with pytest.raises(APIError):
            await client.get_json(self.URL, use_cache=False)

        erwartet = [
            api_infrastructure.RETRY_BACKOFF_SECONDS * 2**i for i in range(api_infrastructure.MAX_TRANSIENT_RETRIES)
        ]
        assert geschlafen == erwartet, f"gewartet wurde {geschlafen}, erwartet war {erwartet}"

    @respx.mock
    async def test_ein_4xx_wird_nicht_wiederholt(self, monkeypatch, client):
        """Gegenprobe: Die Quelle hat auf die Frage geantwortet — dreimal fragen aendert daran nichts.

        Bei einem 4xx ist der Parameter falsch, nicht der Zeitpunkt. Faellt
        dieser Test, laeuft der Retry ueber Antworten statt ueber ihr
        Ausbleiben und holt jede Absage dreifach ein.
        """
        self._ohne_warten(monkeypatch)
        route = respx.get(self.URL).respond(400, text="lotId fehlt")

        with pytest.raises(APIError) as fehler:
            await client.get_json(self.URL, use_cache=False)

        assert route.call_count == 1, f"ein HTTP 400 wurde {route.call_count}-mal abgeholt"
        assert "400" in str(fehler.value)

    @respx.mock
    async def test_ein_429_wird_nicht_wiederholt(self, monkeypatch, client):
        """Auch das ist eine Auskunft: "du fragst zu viel" beantwortet man nicht mit Nachfragen.

        Steht die 429 erst einmal in `RETRY_STATUS_CODES`, macht der Server
        genau das Problem groesser, das die Quelle ihm gerade meldet.
        """
        self._ohne_warten(monkeypatch)
        route = respx.get(self.URL).respond(429, text="slow down")

        with pytest.raises(APIError) as fehler:
            await client.get_json(self.URL, use_cache=False)

        assert route.call_count == 1, f"ein HTTP 429 wurde {route.call_count}-mal abgeholt"
        assert "429" in str(fehler.value)

    @respx.mock
    async def test_ein_5xx_wird_wiederholt_und_die_daten_kommen(self, monkeypatch, client):
        """Der Fall vom 14.9.2026: api.sharedmobility.ch antwortete mit 500, kurz darauf mit 200.

        Ein 5xx ist ein Besetztzeichen mit Statuscode — die Quelle hat nicht
        auf die gestellte Frage geantwortet, sondern ueber ihr eigenes
        Scheitern berichtet. Faellt dieser Test, reicht wieder ein einzelner
        Zappler der Quelle, um den Anrufer leer ausgehen zu lassen.
        """
        self._ohne_warten(monkeypatch)
        route = respx.get(self.URL).mock(
            side_effect=[httpx.Response(500, text="boom"), httpx.Response(200, json={"features": [1]})]
        )

        ergebnis = await client.get_json(self.URL, use_cache=False)

        assert ergebnis == {"features": [1]}
        assert route.call_count == 2, "der zweite Versuch fand gar nicht statt"

    @respx.mock
    async def test_ein_dauerhaftes_5xx_sagt_ab_und_nennt_den_status(self, monkeypatch, client):
        """Wiederholt wird begrenzt — und die Absage nennt weiter den Status.

        Die Gefahr beim Wiederholen im `except`-Zweig: Der Fehler wird
        geschluckt und die Schleife laeuft unten in die allgemeine
        Verbindungsabsage, die "500" nicht mehr enthaelt. Dann steht im Issue
        "Verbindung fehlgeschlagen", wo "HTTP 500" stehen muesste.
        """
        self._ohne_warten(monkeypatch)
        route = respx.get(self.URL).respond(503, text="boom")

        with pytest.raises(APIError) as fehler:
            await client.get_json(self.URL, use_cache=False)

        versuche = api_infrastructure.MAX_TRANSIENT_RETRIES + 1
        assert route.call_count == versuche, f"{route.call_count} Versuche statt {versuche}"
        assert "503" in str(fehler.value), f"die Absage verschweigt den Status: {fehler.value}"

    @respx.mock
    async def test_ein_timeout_wird_nicht_wiederholt(self, monkeypatch, client):
        """Gegenprobe: Wer die Uhr hat vollaufen lassen, laesst sie zweimal vollaufen.

        Wiederholt wird nur, was schnell scheitert. Ein ReadTimeout nach der
        vollen Frist zu wiederholen, verdreifacht die Wartezeit des Anrufers —
        der dann laengst sein eigenes Timeout gezogen hat.
        """
        self._ohne_warten(monkeypatch)
        route = respx.get(self.URL).mock(side_effect=httpx.ReadTimeout("Uhr voll"))

        with pytest.raises(APIError) as fehler:
            await client.get_json(self.URL, use_cache=False)

        assert route.call_count == 1, f"ein Timeout wurde {route.call_count}-mal abgewartet"
        assert "Timeout" in str(fehler.value)

    @respx.mock
    async def test_die_frist_steht_nur_an_einer_stelle(self):
        """Die 30s im Konstruktor und die 30s in der Meldung waren zwei Zahlen.

        Wer die eine anhebt und die andere vergisst, laesst den Server eine
        Frist nennen, die er gar nicht faehrt — und es faellt niemandem auf,
        weil die Meldung ja plausibel aussieht. Geprueft wird deshalb nicht
        der Quelltext, sondern beide Enden gegen denselben verstellten Wert.
        """
        monkeypatch = pytest.MonkeyPatch()
        try:
            monkeypatch.setattr(api_infrastructure, "REQUEST_TIMEOUT", 7.0)
            respx.get(self.URL).mock(side_effect=httpx.ReadTimeout("Uhr voll"))
            client = MobilityHTTPClient()

            assert client._client.timeout.read == 7.0, "der Client faehrt nicht die Konstante"

            with pytest.raises(APIError) as fehler:
                await client.get_json(self.URL, use_cache=False)

            assert "7s" in str(fehler.value), (
                f"die Meldung nennt eine andere Frist als der Client faehrt: {fehler.value}"
            )
            await client.close()
        finally:
            monkeypatch.undo()
