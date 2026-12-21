"""
Integration Tests für den Swiss Road & Mobility MCP Server.

Diese Tests laufen gegen die ECHTEN APIs – kein Mocking!
Warum? Weil wir sicherstellen wollen, dass die APIs noch
so antworten, wie wir es erwarten.

Metapher: Wie eine Probefahrt – wir testen nicht die Theorie,
sondern ob das Auto wirklich fährt.

Ausführen: pytest tests/test_integration.py -v
"""

import pytest
import pytest_asyncio

from swiss_road_mobility_mcp import shared_mobility
from swiss_road_mobility_mcp.api_infrastructure import (
    APIError,
    MobilityHTTPClient,
    RateLimiter,
    haversine_km,
)
from swiss_road_mobility_mcp.ev_charging import (
    find_nearby_chargers,
    get_charger_status,
)
from swiss_road_mobility_mcp.shared_mobility import (
    find_nearby_vehicles,
    list_providers,
    search_stations,
)

# OPS-001: this module hits real APIs — run nightly / manually, never in PR CI.
# Excluded via `pytest -m "not live"`.
pytestmark = pytest.mark.live


# ===========================================================================
# Fixtures
# ===========================================================================


@pytest_asyncio.fixture
async def client():
    """Erstellt einen HTTP-Client für die Tests."""
    c = MobilityHTTPClient()
    c.register_limiter("sharedmobility", RateLimiter(max_requests=10, window_seconds=60))
    c.register_limiter("ev_charging", RateLimiter(max_requests=30, window_seconds=60))
    yield c
    await c.close()


# Zürich HB Koordinaten
ZH_HB_LAT = 47.3769
ZH_HB_LON = 8.5417

# Bern Bahnhof Koordinaten
BERN_LAT = 46.9480
BERN_LON = 7.4474


# ===========================================================================
# Haversine Tests
# ===========================================================================


class TestHaversine:
    """Teste die Distanzberechnung."""

    def test_same_point(self):
        assert haversine_km(47.0, 8.0, 47.0, 8.0) == 0.0

    def test_zurich_bern(self):
        """Zürich → Bern ≈ 95 km Luftlinie."""
        dist = haversine_km(ZH_HB_LAT, ZH_HB_LON, BERN_LAT, BERN_LON)
        assert 90 < dist < 110, f"Zürich-Bern sollte ~95km sein, ist {dist:.1f}km"

    def test_short_distance(self):
        """100m Distanz prüfen."""
        # ~0.001° ≈ 100m
        dist = haversine_km(47.0, 8.0, 47.001, 8.0)
        assert 0.05 < dist < 0.2


# ===========================================================================
# Shared Mobility Tests
# ===========================================================================


class TestSharedMobility:
    """Tests gegen die sharedmobility.ch API."""

    @pytest.mark.asyncio
    async def test_find_nearby_zurich(self, client):
        """Finde Sharing-Angebote am Zürich HB."""
        result = await find_nearby_vehicles(
            client,
            longitude=ZH_HB_LON,
            latitude=ZH_HB_LAT,
            radius_meters=1000,
            only_available=False,
        )
        assert "count" in result
        assert "vehicles" in result
        assert "by_type" in result
        # Zürich HB hat immer irgendwas
        assert result["count"] > 0, "Am Zürich HB sollte es Sharing-Angebote geben"

    # Regressionswache fuer SFOE/sharedmobility#46. Die Quelle beantwortete die
    # Umkreissuche ohne Fahrzeugtyp vom 1. bis 12.10.2026 mit HTTP 500 (ein
    # alter Server hinter dem Hostnamen). Bis zur Behebung stand dieser Test
    # als `xfail(strict=True)` und meldete sich am 12.10.2026 mit XPASS. Jetzt
    # ist er ein gewoehnlicher Test: Faellt die Quelle zurueck, wird der
    # naechtliche Lauf rot. Der Umweg in `_identify_je_typ` faengt das fuer die
    # Nutzer ab; dieser Test sorgt dafuer, dass es jemand merkt.
    @pytest.mark.asyncio
    async def test_umkreissuche_ohne_typ_traegt_wieder(self, client):
        """Die Abfrage, die der Umweg in `_identify_je_typ` ersetzt — direkt gestellt."""
        params = {
            "Geometry": f"{ZH_HB_LON},{ZH_HB_LAT}",
            "Tolerance": "1000",
            "offset": "0",
            "geometryFormat": "esrijson",
        }
        try:
            raw = await shared_mobility._identify(client, params, [])
        except APIError as e:
            raise AssertionError(f"Rueckfall von SFOE/sharedmobility#46? HTTP {e.status_code}") from e
        assert isinstance(raw, list) and raw, "Quelle antwortet, aber ohne Treffer am Zuerich HB"

    @pytest.mark.asyncio
    async def test_find_nearby_with_filter(self, client):
        """Filtere nach E-Bike.

        Bis zum 3.11.2026 stand hier nur «wenn Ergebnisse, dann nur E-Bikes».
        Bei einer leeren Liste laeuft die Schleife nie: Am 31.10. und 1.11.2026,
        als die Quelle auf jede Abfrage `[]` lieferte, blieb dieser Test als
        einziger der Sharing-Tests gruen. Gemessen am 3.11.2026: 50 E-Bikes
        im Umkreis von 1 km um den HB.
        """
        result = await find_nearby_vehicles(
            client,
            longitude=ZH_HB_LON,
            latitude=ZH_HB_LAT,
            radius_meters=2000,
            vehicle_type="E-Bike",
            only_available=False,
        )
        assert result["count"] > 0, "Im Umkreis von 2 km um den HB sollte es E-Bikes geben"
        for v in result["vehicles"]:
            assert "E-Bike" in v.get("vehicle_type", [])

    @pytest.mark.asyncio
    async def test_eine_leere_suche_wird_gegen_das_verzeichnis_geprueft(self, client):
        """Der Pruefweg gegen die echte Quelle: leere Suche, volles Verzeichnis.

        Faellt die Quelle aus wie am 31.10.2026, wirft die Suche statt eines
        «keine Treffer» — dann ist dieser Test rot, und zwar mit dem Wort
        «Störung» in der Meldung statt mit einer Null.
        """
        result = await search_stations(client, search_text="zzqxgibtesnicht")
        assert result["count"] == 0
        assert result["hint"].startswith("Keine Treffer. Geprüft:"), result["hint"]

    @pytest.mark.asyncio
    async def test_search_stations(self, client):
        """Suche nach 'Bahnhof'."""
        result = await search_stations(client, search_text="Bahnhof")
        assert "count" in result
        assert result["count"] > 0, "'Bahnhof' sollte Ergebnisse liefern"

    @pytest.mark.asyncio
    async def test_list_providers(self, client):
        """Liste alle Anbieter auf."""
        result = await list_providers(client)
        assert "count" in result
        assert "providers" in result
        assert result["count"] > 5, "Es sollte mehrere Anbieter geben"
        # Jeder Anbieter hat eine ID und einen Namen
        for p in result["providers"]:
            assert "id" in p
            assert "name" in p


# ===========================================================================
# EV Charging Tests
# ===========================================================================


class TestEVCharging:
    """Tests gegen die ich-tanke-strom.ch API."""

    @pytest.mark.asyncio
    async def test_find_nearby_zurich(self, client):
        """Finde Ladestationen am Zürich HB."""
        result = await find_nearby_chargers(
            client,
            longitude=ZH_HB_LON,
            latitude=ZH_HB_LAT,
            radius_km=2.0,
            include_details=False,
        )
        assert "total_found" in result
        assert "stations" in result
        assert result["total_found"] > 0, "In Zürich sollte es Ladestationen geben"

    @pytest.mark.asyncio
    async def test_find_nearby_with_details(self, client):
        """Finde Ladestationen MIT Detaildaten."""
        result = await find_nearby_chargers(
            client,
            longitude=ZH_HB_LON,
            latitude=ZH_HB_LAT,
            radius_km=1.0,
            include_details=True,
            limit=5,
        )
        assert "stations" in result
        assert result["stations"], "Im Umkreis von 1 km um Zürich HB sollte es Ladestationen geben"
        station = result["stations"][0]
        assert "distance_km" in station
        assert station["distance_km"] <= 1.0
        # Die Stammdaten muessen wirklich ankommen. Seit dem 18.12.2026 kamen
        # sie still nicht mehr an (die OICP-Datei war leer), und dieser Test
        # blieb gruen, weil er nur die Distanz pruefte.
        mit_steckern = [s for s in result["stations"] if s.get("plugs")]
        assert mit_steckern, f"keine Station mit Steckerangaben: {result['stations']}"

    @pytest.mark.asyncio
    async def test_charger_overall_status(self, client):
        """Gesamtstatistik aller Ladepunkte."""
        result = await get_charger_status(client)
        assert "total_charging_points" in result
        assert result["total_charging_points"] > 1000, "Die Schweiz hat >1000 Ladepunkte"
        # Echtzeit heisst: aus der Statusabfrage, nicht aus dem Anfangsstand
        # der Stammdaten. Ohne diese Zeile faellt ein leerer Status nicht auf.
        assert result["points_with_live_status"] > 1000, result
        assert "warning" not in result, result["warning"]

    @pytest.mark.asyncio
    async def test_find_only_available(self, client):
        """Nur freie Stationen in Bern."""
        result = await find_nearby_chargers(
            client,
            longitude=BERN_LON,
            latitude=BERN_LAT,
            radius_km=5.0,
            only_available=True,
            include_details=False,
        )
        assert "stations" in result
        # Ohne diese Zeile prueft die Schleife darunter nichts, sobald keine
        # einzige Station frei gemeldet wird — genau so seit dem 18.12.2026.
        assert result["stations"], "In Bern sollte im Umkreis von 5 km eine Station frei sein"
        for station in result["stations"]:
            assert station.get("status") == "Available"
