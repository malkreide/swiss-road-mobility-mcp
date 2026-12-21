# Herkunft der Fixtures

Aufgezeichnet am **2026-12-21** mit `PYTHONPATH=src python scripts/record_fixtures.py`.

Eine Antwort je **Abfrage**, nicht je Endpunkt: acht Hosts, aber mehr
Abfrageformen als Hosts. Acht Dateien wuerden die Portfolio-Regel erfuellen
und fast nichts belegen.

Der **Schluessel** unten ist die angefragte URL; danach ordnet der Test zu und
nicht nach Reihenfolge. `road_mobility_snapshot` fragt mehrere Quellen in einem
Aufruf ab, und eine Zuordnung nach Reihenfolge waere im gruenen Fall bloss
zufaellig richtig.

Die Antworten stammen aus dem Client von `client_lifecycle.build_client()`
(gleicher User-Agent, gleiches Timeout, gleiche Egress-Allow-List wie im
Betrieb), abgegriffen ueber einen httpx-Response-Hook. Ausgeloest hat sie
jeweils das Werkzeug selbst — so belegt die Aufzeichnung auch, dass das
Werkzeug genau diese Anfrage schickt.

## Was hier fehlt, und warum

- `road_park_rail`: data.opentransportdata.swiss antwortet mit HTTP 403 (nginx, auch auf site_read) — Sperre gegen diesen Anschluss, kein Befund ueber das Werkzeug

Die Verkehrsmeldungen (Phase 2, `opentransportdata.swiss`) verlangen
`OPENTRANSPORTDATA_API_KEY`. Beim Aufzeichnen war **kein Schluessel gesetzt**, deshalb gibt es fuer `road_traffic_situations` keine Aufzeichnung. Das ist eine Luecke im Ordner — und sie steht hier, statt still zu bleiben.

Neu gesetzt ist die Einrueckung; gekuerzt ist allein die **Zahl** der
Listeneintraege. Kein Feld eines behaltenen Eintrags ist angetastet, und
Zaehlfelder daneben stehen wie geliefert.

Die Fehlerpfade — Timeout, 5xx, leere Trefferliste — bleiben handgeschrieben.
Sie lassen sich nicht auf Zuruf aufzeichnen und sind als Erfindung in Ordnung.
Ausnahme: Liefert die Quelle beim Aufzeichnen *von sich aus* einen Fehler, auf
den das Werkzeug weiterarbeitet, steht er hier mit seinem **Status** — und wird
mit diesem Status abgespielt.

## `charger_1.json`

- **Werkzeuge:** `road_find_charger`, `road_mobility_snapshot`
- **Schluessel:** `https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi/locations?limit=1000`
- **Auswahl:** 62 von 1082 Listeneintraegen (je Liste die ersten 3), aus 2921075 Bytes Rohantwort
- **Groesse:** 12853 Bytes
- **SHA-256:** `cfb3a59da14720dc2e18f868b8d4695a5413ff5349113419379a1166f4c84aa2`

## `charger_2.json`

- **Werkzeuge:** `road_find_charger`, `road_mobility_snapshot`
- **Schluessel:** `https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi/locations?offset=1000&limit=1000`
- **Auswahl:** 31 von 1028 Listeneintraegen (je Liste die ersten 3), aus 2006403 Bytes Rohantwort
- **Groesse:** 8006 Bytes
- **SHA-256:** `c5184ef870d556d3c88b8ec2696e74730251f3392f983b5f0a1837437de92b7c`

## `charger_3.json`

- **Werkzeuge:** `road_find_charger`, `road_mobility_snapshot`
- **Schluessel:** `https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi/locations?offset=2000&limit=1000`
- **Auswahl:** 3 von 1000 Listeneintraegen (je Liste die ersten 3), aus 1072055 Bytes Rohantwort
- **Groesse:** 2036 Bytes
- **SHA-256:** `eb07c5e5784044e44c813e4750da5281e30635a69332aee4e108395c10fb75c3`

## `charger_4.json`

- **Werkzeuge:** `road_find_charger`, `road_mobility_snapshot`
- **Schluessel:** `https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi/locations?offset=3000&limit=1000`
- **Auswahl:** 18 von 1015 Listeneintraegen (je Liste die ersten 3), aus 2031321 Bytes Rohantwort
- **Groesse:** 5544 Bytes
- **SHA-256:** `9bdedbb522224d31902c8017cc1337dde60959d770ea8a5ca51f1c7bf93c00cd`

## `charger_5.json`

- **Werkzeuge:** `road_find_charger`, `road_mobility_snapshot`
- **Schluessel:** `https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi/locations?offset=4000&limit=1000`
- **Auswahl:** 54 von 692 Listeneintraegen (je Liste die ersten 3), aus 1158282 Bytes Rohantwort
- **Groesse:** 10491 Bytes
- **SHA-256:** `7818e5ed058f89c1dc8c346f257889901aa26732076fd82cb4f12438e1ba8edb`

## `charger_6.json`

- **Werkzeuge:** `road_find_charger`, `road_mobility_snapshot`
- **Schluessel:** `https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi/status?date_from=2000-01-01T00%3A00%3A00Z&limit=5000`
- **Auswahl:** 3 von 5000 Listeneintraegen (je Liste die ersten 3), aus 765166 Bytes Rohantwort
- **Groesse:** 704 Bytes
- **SHA-256:** `f39714cd5280a6400a1c8df30a27c5f2ce0acc441590e49d403e7f607db89e29`

## `charger_7.json`

- **Werkzeuge:** `road_find_charger`
- **Schluessel:** `https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi/status?date_from=2026-12-20T17%3A06%3A18Z&limit=5000`
- **Auswahl:** 3 von 5000 Listeneintraegen (je Liste die ersten 3), aus 780106 Bytes Rohantwort
- **Groesse:** 713 Bytes
- **SHA-256:** `f966e3ac3820a267dcab70a4fe871084dfddc7ff311096757663a4ed06eb56dd`

## `charger_8.json`

- **Werkzeuge:** `road_find_charger`, `road_mobility_snapshot`
- **Schluessel:** `https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi/status?date_from=2026-12-21T08%3A16%3A02Z&limit=5000`
- **Auswahl:** 3 von 222 Listeneintraegen (je Liste die ersten 3), aus 33992 Bytes Rohantwort
- **Groesse:** 836 Bytes
- **SHA-256:** `eb76be157976e1627e236eec2eb9a66ff0bfbcd63a705e971e4f0999f6861826`

## `classify_road_1.json`

- **Werkzeuge:** `road_classify_road`
- **Schluessel:** `https://api3.geo.admin.ch/rest/services/ech/MapServer/identify?geometry=7.4396%2C46.949&geometryFormat=geojson&geometryType=esriGeometryPoint&imageDisplay=1000%2C1000%2C96&mapExtent=7.429600000000001%2C46.939%2C7.4496%2C46.958999999999996&tolerance=50&layers=all%3Ach.swisstopo.swisstlm3d-strassen&sr=4326&lang=de&returnGeometry=false`
- **Auswahl:** 3 von 22 Listeneintraegen (je Liste die ersten 3), aus 6815 Bytes Rohantwort
- **Groesse:** 1257 Bytes
- **SHA-256:** `0eaf2867fa3f4fc5ea68d2d2a26a298471d412e64da3692e6243bfa335579818`

## `geocode_1.json`

- **Werkzeuge:** `road_geocode_address`
- **Schluessel:** `https://api3.geo.admin.ch/rest/services/api/SearchServer?searchText=Bundesplatz+3%2C+Bern&type=locations&origins=address&returnGeometry=true&limit=5&lang=de&sr=4326`
- **Auswahl:** ungekuerzt
- **Groesse:** 1093 Bytes
- **SHA-256:** `34c49d20803926874da567f80df3a9714a5d5e1b9f880ade4523c255530a5468`

## `reverse_geocode_1.json`

- **Werkzeuge:** `road_reverse_geocode`
- **Schluessel:** `https://api3.geo.admin.ch/rest/services/ech/MapServer/identify?geometry=7.4396%2C46.949&geometryFormat=geojson&geometryType=esriGeometryPoint&imageDisplay=500%2C500%2C96&mapExtent=7.4346000000000005%2C46.943999999999996%2C7.4446%2C46.954&tolerance=30&layers=all%3Ach.swisstopo.amtliches-gebaeudeadressverzeichnis&sr=4326&lang=de&returnGeometry=false&limit=3`
- **Auswahl:** ungekuerzt
- **Groesse:** 1988 Bytes
- **SHA-256:** `cf8407dfb9785ce2381ce53ab4ad090b1d2b56f1f14a0fca2094aaa5b89e7d39`

## `sharing_nearby_1.json`

- **Werkzeuge:** `road_find_sharing`, `road_mobility_snapshot`
- **Schluessel:** `https://api.sharedmobility.ch/v1/sharedmobility/identify?Geometry=7.4396%2C46.949&Tolerance=500&offset=0&geometryFormat=esrijson`
- **Auswahl:** 6 von 53 Listeneintraegen (je Liste die ersten 3), aus 47383 Bytes Rohantwort
- **Groesse:** 3168 Bytes
- **SHA-256:** `d73f0f5405a788070ecd3488ba824be4eb514826154b2f863b665f6996baed05`

## `sharing_providers_1.json`

- **Werkzeuge:** `road_sharing_providers`
- **Schluessel:** `https://api.sharedmobility.ch/v1/sharedmobility/providers`
- **Auswahl:** ungekuerzt — der Server liest diese Liste ganz, ein Schnitt behauptete einen kleineren Bestand
- **Groesse:** 25130 Bytes
- **SHA-256:** `9cbfc3063b7c9a714209367516cb159d977684b800a646d4bdf4158175135cda`

## `sharing_search_1.json`

- **Werkzeuge:** `road_search_sharing`
- **Schluessel:** `https://api.sharedmobility.ch/v1/sharedmobility/find?searchText=Bern&searchField=ch.bfe.sharedmobility.station.name&offset=0&geometryFormat=esrijson`
- **Auswahl:** 9 von 56 Listeneintraegen (je Liste die ersten 3), aus 46220 Bytes Rohantwort
- **Groesse:** 3714 Bytes
- **SHA-256:** `f3a54090fc099d63c27378337242a22190b3f47a1c1efaa2bbec6de946cd17f6`

## `snapshot_1.json`

- **Werkzeuge:** `road_mobility_snapshot`
- **Schluessel:** `https://api.emobility-prod.prometheon.bfe.admin.ch/ocpi/status?date_from=2026-12-20T17%3A06%3A37Z&limit=5000`
- **Auswahl:** 3 von 5000 Listeneintraegen (je Liste die ersten 3), aus 780102 Bytes Rohantwort
- **Groesse:** 710 Bytes
- **SHA-256:** `2ef14e3f8cec954b8bfc4065014b483e8b3af0c856c6038546aca5f2a686a0e6`

## `snapshot_2.json`

- **Werkzeuge:** `road_mobility_snapshot`
- **Schluessel:** `https://transport.opendata.ch/v1/locations?x=46.949&y=7.4396&type=station`
- **Auswahl:** 3 von 10 Listeneintraegen (je Liste die ersten 3), aus 1423 Bytes Rohantwort
- **Groesse:** 719 Bytes
- **SHA-256:** `140de7173b77de60bcd5f53b76a15e6253c917d4e969e916c944c7e2b5a1f472`
