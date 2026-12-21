"""
E-Ladestationen Client – Zugriff auf ich-tanke-strom.ch Daten.

Stell dir das vor wie eine Tankstellenkarte für Elektroautos:
Wo kann ich laden? Ist die Station frei? Welcher Stecker passt?

Datenquelle: Bundesamt für Energie (BFE), ich-tanke-strom.ch,
OCPI-Schnittstelle (öffentlich, kein API-Key nötig).
Dokumentation: https://github.com/SFOE/ichtankestrom_Documentation

Warum OCPI und nicht mehr data.geo.admin.ch: Bis Ende 2026 lagen Status und
Stammdaten als OICP-Dateien unter `data.geo.admin.ch/.../status/...json` und
`.../data/...json`. Das BFE hat auf eine OCPI-Schnittstelle umgestellt («gilt
ab Dezember 2026») und die beiden Dateien am 18.12.2026 um 06:19 UTC geleert:
seither `{"EVSEStatuses": []}` und `{"EVSEData": []}` mit HTTP 200. Der Server
meldete darauf jede Station als «Status unbekannt», «nur freie» fand nichts,
und die Gesamtstatistik zählte 0 Ladepunkte — alles ohne Fehler.

Architektur:
- Standorte samt Ladepunkten und Steckern: `GET /locations`, seitenweise
  (Kopf `Link: rel="next"`), 30 Minuten im Cache. Die Umkreissuche filtert
  lokal mit der Haversine-Formel.
- Echtzeit-Status: `GET /status?date_from=…`, 2 Minuten im Cache. Der Status
  in den Standorten ist nur der Anfangsstand und kann Wochen alt sein; er
  gilt nur für Ladepunkte, zu denen die Statusabfrage nichts liefert, und
  wird dann als solcher ausgewiesen.

Metapher: Statt jedes Mal die Telefonzentrale anzurufen,
haben wir ein Telefonbuch im Schrank — und rufen nur für den Belegtstatus an.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from .api_infrastructure import APIError, MobilityHTTPClient, haversine_km

logger = logging.getLogger("swiss-road-mobility-mcp")

# Optional progress callback: (done, total, message) -> awaitable (SDK-003).
ProgressCallback = Callable[[float, float, str], Awaitable[None]]


async def _report(cb: ProgressCallback | None, done: float, total: float, message: str) -> None:
    """Invoke the progress callback if one was supplied (no-op otherwise)."""
    if cb is not None:
        await cb(done, total, message)


# OCPI-Schnittstelle von ich-tanke-strom.ch (BFE)
OCPI_BASE = "https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi"
LOCATIONS_URL = f"{OCPI_BASE}/locations"
STATUS_URL = f"{OCPI_BASE}/status"

# Seitengrössen: die Höchstwerte der Schnittstelle (Standorte 1–1000,
# Status 1–5000). Weniger hiesse nur mehr Anfragen für dieselben Daten.
LOCATIONS_LIMIT = 1000
STATUS_LIMIT = 5000

# `date_from` ist bei der Statusabfrage Pflicht. Ein fester Anfang statt
# «jetzt minus x»: gefragt ist der aktuelle Stand *aller* Ladepunkte, nicht die
# Änderungen der letzten Minuten — und eine feste Adresse lässt sich
# aufzeichnen und wieder abspielen.
STATUS_SEIT = "2000-01-01T00:00:00Z"

# Obergrenze gegen eine Endlosschleife, falls die Quelle immer weiter
# verweist. Gemessen am 21.12.2026: 5 Seiten Standorte, 3 Seiten Status.
MAX_SEITEN = 30

# OCPI-Statuscode für Erfolg (im Antwortkörper, zusätzlich zu HTTP 200).
OCPI_ERFOLG = 1000

# OCPI-Status → die Werte, die dieses Werkzeug seit jeher ausgibt. Die Ausgabe
# bleibt damit für Aufrufer stabil; neu sind nur «Reserved» und «Planned».
OCPI_STATUS = {
    "AVAILABLE": "Available",
    "CHARGING": "Occupied",
    "BLOCKED": "Occupied",  # zugeparkt, ohne zu laden — belegt ist belegt
    "RESERVED": "Reserved",
    "OUTOFORDER": "OutOfService",
    "INOPERATIVE": "OutOfService",
    "PLANNED": "Planned",
    "UNKNOWN": "Unknown",
}
# Ein abgebauter Ladepunkt bleibt laut BFE zur Synchronisation in den Daten.
# Er ist kein Ladepunkt mehr und wird nirgends mitgezählt.
REMOVED = "REMOVED"

# Status-Mapping
STATUS_MAP = {
    "Available": "🟢 Frei",
    "Occupied": "🔴 Besetzt",
    "Reserved": "🟡 Reserviert",
    "OutOfService": "⚫ Ausser Betrieb",
    "Planned": "🔵 In Planung",
    "Unknown": "⚪ Status unbekannt",
}

# Welcher Ladepunkt-Status den Standort beschreibt: «frei», sobald einer frei ist.
STANDORT_RANG = ["Available", "Occupied", "Reserved", "OutOfService", "Planned", "Unknown"]

# OCPI-Steckernorm → Bezeichnung, wie sie an der Säule steht.
STECKER = {
    "IEC_62196_T2": "Typ 2",
    "IEC_62196_T2_COMBO": "CCS (Combo 2)",
    "IEC_62196_T1": "Typ 1",
    "IEC_62196_T1_COMBO": "CCS (Combo 1)",
    "CHADEMO": "CHAdeMO",
    "DOMESTIC_F": "Schuko",
    "DOMESTIC_J": "Typ 13 (Haushalt CH)",
    "DOMESTIC_K": "Typ 23 (Haushalt CH)",
}
FORMAT = {"SOCKET": "Steckdose", "CABLE": "Kabel"}

StatusSchluessel = tuple[str, str, str, str]


def _ocpi_daten(antwort: Any, was: str) -> Any:
    """Packt den OCPI-Umschlag aus und prüft den Statuscode im Körper.

    HTTP 200 allein heisst bei OCPI nicht Erfolg: der eigentliche Bescheid
    steht in `status_code`. Ein anderer Wert als 1000 ist eine Absage der
    Quelle, und zwar eine mit Begründung — die gehört in die Meldung.
    """
    if not isinstance(antwort, dict) or "status_code" not in antwort:
        raise APIError(f"BFE-Ladestationen ({was}): Antwort ohne OCPI-Umschlag.")
    if antwort.get("status_code") != OCPI_ERFOLG:
        raise APIError(
            f"BFE-Ladestationen ({was}): OCPI-Status {antwort.get('status_code')} "
            f"({antwort.get('status_message') or 'ohne Begründung'})."
        )
    return antwort.get("data")


async def _load_locations(client: MobilityHTTPClient) -> list[dict]:
    """Lädt alle Ladestandorte (mit Ladepunkten und Steckern), seitenweise.

    Weitergeblättert wird, solange die Quelle eine nächste Seite nennt. Eine
    Liste ist nie vollständig, nur weil eine Seite kürzer war als verlangt.
    """
    standorte: list[dict] = []
    url: str = LOCATIONS_URL
    params: dict | None = {"limit": LOCATIONS_LIMIT}
    for _ in range(MAX_SEITEN):
        try:
            antwort, naechste = await client.get_json_page(
                url,
                params,
                cache_prefix="ev_locations",
                cache_ttl=1800.0,  # 30 Min – Standorte ändern sich selten
                limiter_name="ev_charging",
            )
        except APIError:
            raise
        except Exception as e:
            raise APIError(f"Ladestationen-Daten nicht abrufbar: {e}") from e
        seite = _ocpi_daten(antwort, "Standorte")
        if not isinstance(seite, list):
            raise APIError("BFE-Ladestationen (Standorte): `data` ist keine Liste.")
        standorte.extend(seite)
        if not naechste:
            break
        url, params = naechste, None
    else:
        # Abbrechen statt still kürzen: eine halbe Liste sähe aus wie die ganze.
        raise APIError(f"BFE-Ladestationen (Standorte): mehr als {MAX_SEITEN} Seiten — abgebrochen.")

    sichtbar = [s for s in standorte if s.get("publish", True)]
    if not sichtbar:
        # Leer ist bei dieser Quelle keine Auskunft: die Schweiz hat Tausende
        # öffentliche Ladepunkte. Genau so sah die Störung vom 18.12.2026 aus.
        raise APIError(
            "Die BFE-Schnittstelle lieferte keine Ladestandorte. Das ist eine "
            "Störung der Quelle, kein Befund über die Schweiz."
        )
    return sichtbar


async def _load_status(client: MobilityHTTPClient) -> tuple[dict[StatusSchluessel, str], bool]:
    """Lädt den Echtzeit-Status aller Ladepunkte.

    Returns: (Schlüssel → OCPI-Status, vollständig). Der Schlüssel ist
    `(country_code, party_id, location_id, evse_uid)` — nur zusammen eindeutig.

    Die Schnittstelle liefert höchstens 5000 Einträge je Abfrage, ohne
    `offset` und ohne `Link`-Kopf. Weitergefragt wird deshalb ab dem Zeitpunkt
    des letzten Eintrags. Gefiltert wird dort nach Eingangszeit, die nach der
    Änderungszeit liegt: so überlappen sich die Seiten, statt Lücken zu lassen.
    Doppelte werden über den Schlüssel zusammengelegt, der spätere gilt.
    """
    status: dict[StatusSchluessel, str] = {}
    seit = STATUS_SEIT
    for _ in range(MAX_SEITEN):
        antwort = await client.get_json(
            STATUS_URL,
            {"date_from": seit, "limit": STATUS_LIMIT},
            cache_prefix="ev_status",
            cache_ttl=120.0,  # 2 Min – Echtzeit-Daten
            limiter_name="ev_charging",
        )
        seite = _ocpi_daten(antwort, "Status")
        if not isinstance(seite, list):
            raise APIError("BFE-Ladestationen (Status): `data` ist keine Liste.")
        for rec in seite:
            schluessel = (
                str(rec.get("country_code", "")),
                str(rec.get("party_id", "")),
                str(rec.get("location_id", "")),
                str(rec.get("evse_uid", "")),
            )
            if rec.get("status"):
                status[schluessel] = rec["status"]
        if len(seite) < STATUS_LIMIT:
            return status, True
        naechster = str(seite[-1].get("last_updated", ""))
        if not naechster or naechster <= seit:
            # Mehr als eine volle Seite mit demselben Zeitpunkt: weiterfragen
            # brächte dieselbe Seite. Lieber unvollständig und gesagt.
            logger.warning("Status-Abfrage kommt bei %s nicht weiter — Status unvollständig.", seit)
            return status, False
        seit = naechster
    logger.warning("Status-Abfrage nach %s Seiten abgebrochen — Status unvollständig.", MAX_SEITEN)
    return status, False


def _standort_id(loc: dict) -> str:
    """Eindeutige Kennung eines Standorts: Land/Betreiber/ID, wie im OCPI-Pfad."""
    return f"{loc.get('country_code', '')}/{loc.get('party_id', '')}/{loc.get('id', '')}"


def _ladepunkte(loc: dict, status_map: dict[StatusSchluessel, str]) -> list[dict]:
    """Die Ladepunkte eines Standorts mit ihrem Status; abgebaute fallen weg."""
    punkte = []
    for evse in loc.get("evses") or []:
        uid = str(evse.get("uid", ""))
        schluessel = (str(loc.get("country_code", "")), str(loc.get("party_id", "")), str(loc.get("id", "")), uid)
        live = schluessel in status_map
        roh = status_map[schluessel] if live else evse.get("status", "UNKNOWN")
        if roh == REMOVED:
            continue
        status = OCPI_STATUS.get(roh, "Unknown")
        punkte.append(
            {
                "evse_id": evse.get("evse_id") or uid,
                "status": status,
                "status_display": STATUS_MAP.get(status, f"⚪ {status}"),
                "status_live": live,
                "connectors": evse.get("connectors") or [],
            }
        )
    return punkte


def _standort_status(punkte: list[dict]) -> str:
    """Ein Standort ist frei, sobald einer seiner Ladepunkte frei ist."""
    vorhanden = {p["status"] for p in punkte}
    for status in STANDORT_RANG:
        if status in vorhanden:
            return status
    return "Unknown"


def _stecker_text(connector: dict) -> str:
    norm = connector.get("standard", "")
    name = STECKER.get(norm, norm or "unbekannt")
    form = FORMAT.get(connector.get("format", ""))
    return f"{name} ({form})" if form else name


def _leistung_text(connector: dict) -> str | None:
    watt = connector.get("max_electric_power")
    if not isinstance(watt, (int, float)) or watt <= 0:
        return None
    kw = watt / 1000
    kw_text = f"{kw:.0f}" if kw == int(kw) else f"{kw:.1f}"
    art = "DC" if connector.get("power_type") == "DC" else "AC"
    return f"{kw_text} kW ({art})"


def _station(loc: dict, punkte: list[dict], include_details: bool) -> dict:
    """Wandelt einen OCPI-Standort in ein LLM-freundliches Format um."""
    coords = loc.get("coordinates") or {}
    status = _standort_status(punkte)
    station: dict[str, Any] = {
        "id": _standort_id(loc),
        "name": (loc.get("name") or "").strip(),
        "latitude": float(coords["latitude"]),
        "longitude": float(coords["longitude"]),
        "status": status,
        "status_display": STATUS_MAP.get(status, f"⚪ {status}"),
        "available_points": sum(1 for p in punkte if p["status"] == "Available"),
        "total_points": len(punkte),
    }
    if not include_details:
        return station

    operator = (loc.get("operator") or {}).get("name")
    station["operator"] = operator or loc.get("party_id", "")
    teile = [loc.get("address"), " ".join(t for t in (loc.get("postal_code"), loc.get("city")) if t)]
    station["address"] = ", ".join(" ".join(str(t).split()) for t in teile if t and str(t).strip())

    stecker: list[str] = []
    leistung: list[str] = []
    for p in punkte:
        for c in p["connectors"]:
            text = _stecker_text(c)
            if text not in stecker:
                stecker.append(text)
            kw = _leistung_text(c)
            if kw and kw not in leistung:
                leistung.append(kw)
    if stecker:
        station["plugs"] = stecker
    if leistung:
        station["charging_power"] = sorted(leistung, key=lambda t: -float(t.split()[0]))
    station["is_open_24h"] = bool((loc.get("opening_times") or {}).get("twentyfourseven"))
    station["charging_points"] = [
        {k: p[k] for k in ("evse_id", "status", "status_display", "status_live")} for p in punkte
    ]
    return station


def _koordinaten(loc: dict) -> tuple[float, float] | None:
    coords = loc.get("coordinates") or {}
    try:
        return float(coords["latitude"]), float(coords["longitude"])
    except (KeyError, TypeError, ValueError):
        return None


async def _status_oder_hinweis(client: MobilityHTTPClient) -> tuple[dict[StatusSchluessel, str], str | None]:
    """Echtzeit-Status, oder ein leerer Satz samt Hinweis, warum er fehlt.

    Ohne Status bleiben die Standorte nutzbar — aber nur mit dem Anfangsstand
    aus den Stammdaten, und das muss in der Antwort stehen.
    """
    try:
        status_map, vollstaendig = await _load_status(client)
    except APIError as e:
        logger.warning(f"Status-Daten nicht abrufbar: {e}")
        return {}, "Echtzeit-Status nicht abrufbar; der Status stammt aus den Stammdaten und kann veraltet sein."
    if not status_map:
        return (
            {},
            "Die Quelle lieferte keinen Echtzeit-Status; der Status stammt aus den Stammdaten und kann veraltet sein.",
        )
    if not vollstaendig:
        return status_map, "Echtzeit-Status unvollständig geladen; fehlende Ladepunkte zeigen den Stand der Stammdaten."
    return status_map, None


async def find_nearby_chargers(
    client: MobilityHTTPClient,
    longitude: float,
    latitude: float,
    radius_km: float = 2.0,
    only_available: bool = False,
    include_details: bool = True,
    limit: int = 20,
    on_progress: ProgressCallback | None = None,
) -> dict:
    """
    Sucht E-Ladestationen im Umkreis einer Koordinate.

    Strategie: Standorte laden (gecacht), dann lokal mit
    Haversine-Formel filtern. Schneller und API-schonender
    als bei jeder Suche den Bund-Server zu kontaktieren.

    Args:
        longitude: Längengrad (z. B. 8.5417 für Zürich HB)
        latitude: Breitengrad (z. B. 47.3769 für Zürich HB)
        radius_km: Suchradius in km (0.1–50)
        only_available: Nur Standorte mit mindestens einem freien Ladepunkt
        include_details: Stammdaten anreichern (Stecker, Leistung, Betreiber)
        limit: Max. Ergebnisse
    """
    # SDK-003: granular progress over the data loads.
    total_steps = 3.0 if include_details else 2.0

    # 1. Standorte und Status laden
    standorte = await _load_locations(client)
    await _report(on_progress, 1, total_steps, f"{len(standorte)} Ladestandorte geladen")
    status_map, hinweis = await _status_oder_hinweis(client)
    await _report(on_progress, 2, total_steps, "Echtzeit-Status geladen")

    # 2. Filtern nach Distanz
    results = []
    for loc in standorte:
        punkt = _koordinaten(loc)
        if punkt is None:
            continue
        dist = haversine_km(latitude, longitude, punkt[0], punkt[1])
        if dist <= radius_km:
            punkte = _ladepunkte(loc, status_map)
            if not punkte:
                continue  # nur abgebaute Ladepunkte
            station = _station(loc, punkte, include_details)
            station["distance_km"] = round(dist, 2)
            results.append(station)
    if include_details:
        await _report(on_progress, 3, total_steps, "Stammdaten angereichert")

    # 3. Sortieren nach Distanz
    results.sort(key=lambda x: x.get("distance_km", 999))

    # 4. Filtern nach Verfügbarkeit
    if only_available:
        results = [r for r in results if r.get("status") == "Available"]

    # Statistik
    status_counts: dict[str, int] = {}
    for r in results:
        s = r.get("status", "Unknown")
        status_counts[s] = status_counts.get(s, 0) + 1

    total = len(results)
    results = results[:limit]

    antwort = {
        "search": {
            "latitude": latitude,
            "longitude": longitude,
            "radius_km": radius_km,
            "only_available": only_available,
        },
        "total_found": total,
        "returned": len(results),
        "status_summary": {STATUS_MAP.get(k, k): v for k, v in status_counts.items()},
        "stations": results,
        "source": "ich-tanke-strom.ch (Bundesamt für Energie BFE)",
        "hint": (
            "Status-Daten sind Echtzeit. Ein Standort gilt als 'Frei', sobald "
            "einer seiner Ladepunkte frei ist; available_points/total_points "
            "nennen die Zahl. Stecker und Leistung kommen aus den Stammdaten."
        ),
    }
    if hinweis:
        antwort["warning"] = hinweis
    return antwort


async def get_charger_status(
    client: MobilityHTTPClient,
    station_ids: list[str] | None = None,
) -> dict:
    """
    Prüft den Echtzeit-Status von Ladestationen.

    Args:
        station_ids: Standort-IDs aus road_find_charger (z. B. "CH/SUI/46455")
                     oder Ladepunkt-IDs (EVSE-ID, z. B. "CH*SUI*E1951").
                     Wenn leer: Gesamtstatistik über alle Ladepunkte.
    """
    standorte = await _load_locations(client)
    status_map, hinweis = await _status_oder_hinweis(client)

    if station_ids:
        nach_standort = {_standort_id(loc): loc for loc in standorte}
        nach_punkt: dict[str, dict] = {}
        for loc in standorte:
            for p in _ladepunkte(loc, status_map):
                nach_punkt.setdefault(p["evse_id"], p)

        results: dict[str, dict] = {}
        for sid in station_ids:
            if sid in nach_standort:
                punkte = _ladepunkte(nach_standort[sid], status_map)
                status = _standort_status(punkte)
                results[sid] = {
                    "status": status,
                    "display": STATUS_MAP.get(status, f"⚪ {status}"),
                    "available_points": sum(1 for p in punkte if p["status"] == "Available"),
                    "total_points": len(punkte),
                }
            elif sid in nach_punkt:
                p = nach_punkt[sid]
                results[sid] = {"status": p["status"], "display": p["status_display"], "status_live": p["status_live"]}
            else:
                results[sid] = {"status": "Not found", "display": "⚪ Not found"}
        antwort: dict[str, Any] = {"requested": len(station_ids), "stations": results}
        if hinweis:
            antwort["warning"] = hinweis
        return antwort

    # Gesamtstatistik
    counts: dict[str, int] = {}
    total = live = 0
    for loc in standorte:
        for p in _ladepunkte(loc, status_map):
            total += 1
            live += p["status_live"]
            counts[p["status"]] = counts.get(p["status"], 0) + 1

    antwort = {
        "total_charging_points": total,
        "total_locations": len(standorte),
        "points_with_live_status": live,
        "status_distribution": {STATUS_MAP.get(k, k): v for k, v in sorted(counts.items())},
        "source": "ich-tanke-strom.ch (Bundesamt für Energie BFE, Echtzeit)",
    }
    if hinweis:
        antwort["warning"] = hinweis
    return antwort
