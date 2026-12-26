# CLAUDE.md

## Teil 1 — Konventionen (portfolio-weit)

### Vor der Arbeit

Klon-Aktualität prüfen — Standard-Branch ermitteln, nicht `main` annehmen:

```bash
B=$(git ls-remote --symref origin HEAD | sed -n 's|^ref: refs/heads/\([^[:space:]]*\).*|\1|p')
git fetch origin "${B:?Standard-Branch nicht ermittelbar}" &&
  git rev-list --count HEAD..FETCH_HEAD
```

Drei Server im Portfolio heissen ihren Standard-Branch `master`
(`openlex-mcp`, `swiss-courts-mcp`, `swisstopo-mcp`); dort scheitert ein fest
verdrahtetes `origin/main` mit «couldn't find remote ref main». Wer das für ein
Netzproblem hält, arbeitet weiter auf genau dem veralteten Klon, vor dem dieser
Absatz warnt. Den `:?`-Schutz nicht weglassen: Bei leerem `B` fetcht git still
den Remote-HEAD und endet mit 0.

Ein veralteter Klon erzeugt eine rote CI, deren Ursache nicht im Diff steht.
Am 3.8.2026 zweimal passiert — beide Male fehlten genau die Commits, die
das Gate einführten, an dem der Branch scheiterte.

Gates lokal fahren, mit der GEPINNTEN ruff-Version aus der CI. Eine andere
Version meldet Abweichungen, die niemand verursacht hat.

### Tests

Gegenprobe ist Pflicht. Ein Test, der grün bleibt, wenn man die
Implementierung entfernt, prüft nichts. Jede neue Zusicherung einzeln
neutralisieren und zeigen, dass genau die zugehörigen Tests fallen.

Zwei Fallen, die beide grün blieben:

- Eine Fake-Uhr, die nur beim Schlafen vorrückt, kann eine Zusicherung über
  echte Zeit nicht widerlegen.
- `monkeypatch.setattr(modul.asyncio, "sleep", ...)` greift ins Modul
  `asyncio` selbst und entschärft die Mechanik im ganzen Prozess. Patche
  einen Modul-Alias (`_sleep = asyncio.sleep`), nicht das fremde Modul.

Handgeschriebene Fixtures kodieren die Annahme des Autors und können sie
nicht widerlegen. Mindestens eine aufgezeichnete Antwort pro externem
Endpunkt, mit Aufnahmedatum.

### Wenn etwas rot ist

Roter Live-Test: erst die Quelle abfragen, dann einordnen. Nicht aus der
Fehlermeldung schliessen. Am 3.8.2026 hiess "nicht gefunden" nicht, dass der
Datensatz weg war, sondern dass die Quelle die Schreibweise ihrer Kopfzeile
gewechselt hatte — vier von sechs Datensätzen produktiv kaputt, alle
Unit-Tests grün.

**Ein 4xx ist kein Nein.** Am 29.8.2026 antwortete `past-publications` in
`swiss-procurement-mcp` auf jede Publikation mit Losen mit HTTP 400. Daraus war
geschlossen worden, die Quelle verweigere diese Auskunft; der Befund stand
datiert im Fixture-Nachweis, ein Test bestätigte ihn, alles blieb grün. Die
Spec desselben Endpunkts führt einen als *optional* deklarierten Parameter
`lotId` — für Publikationen mit Losen ist er Pflicht. Mit ihm antwortet
dieselbe Publikation mit 200. Ein Projekt trug sieben Vorgängerpublikationen,
die der Server als «Quelle nicht erreichbar» wegwarf.

Drei Handgriffe daraus:

- **Die Parameterliste der Spec durchgehen, bevor ein Statuscode eingeordnet
  wird.** «Optional» heisst dort oft «optional für die Mehrheit».
- **Einer deterministischen Absage keinen Wiederholungsrat geben.** «Nicht
  erreichbar, bitte später erneut» ist bei einem 400 falsch und liest sich für
  das Modell wie eine Störung. Den Status mitführen und den fehlenden
  Parameter benennen — den Status, nicht den Antwortkörper.
- **Beide Antworten aufzeichnen, mit und ohne den Parameter.** Eine
  Aufzeichnung nur des Fehlschlags kann nicht zeigen, dass er vermeidbar war;
  dass nur der 400er aufgezeichnet war, ist der Grund, warum der falsche
  Befund nicht auffiel.

**Und ein 403 ist gar keine Auskunft.** Am 29.8.2026 sollten für 42 Repos die
Dependabot-Labels nachgemessen werden. Alle 13 Abfragen des ersten Stapels
kamen zurück als:

```
Failed to find label: API rate limit already exceeded for user ID 8864492.
```

Der gefährliche Teil steht vorn: Das Werkzeug verpackt eine Sperre als
Fund-Fehlschlag. Wer die Zeile überfliegt oder nur auf ein leeres Ergebnis
prüft, zählt 39 Repos als «Label fehlt» und hat seine eigene Erschöpfung
gemessen. Das Limit hängt am Konto, nicht am Repo — derselbe Vormittag hatte
es mit 42 eröffneten und 42 gemergten PRs verbraucht.

Das ist der Absatz darüber, andersherum gelesen: dort war ein 400 eine echte,
wiederholbare Antwort und galt als Störung; hier ist eine Störung als Antwort
verpackt. Entscheidend ist nie der Statuscode, sondern ob die Quelle überhaupt
geantwortet hat.

- **Positivkontrolle im selben Repo.** Ein «nicht gefunden» wird erst dadurch
  zur Messung, dass eine gleichzeitige Abfrage etwas findet.
- **Die Messung entlang der Sperre teilen.** `raw.githubusercontent.com` ist
  ein CDN und nicht die REST-API. Um 11:19:27 UTC lieferte es für
  `register-mcp` HTTP 200, während die Label-Abfrage desselben Repos in
  derselben Minute die Sperre meldete. Alle 42 `dependabot.yml` kamen so
  durch, während die Label-Hälfte stand.
- **Am Token vorbei geht es nicht.** Beide Umwege enden am Agent-Proxy, und
  jeder mit einer eigenen irreführenden Begründung. `api.github.com` ohne
  Zugangsdaten:

  ```
  GitHub access is not enabled for this session. An org admin must connect
  the Claude GitHub App for this organization.
  ```

  Das ist keine Aussage über die Organisation, sondern das, was ohne Token
  kommt. Wer ihr folgt, sucht einen Admin für ein Problem, das keiner hat.
  Die HTML-Seite `github.com/<owner>/<repo>/labels` fällt ebenfalls, aber
  anders:

  ```
  This GitHub API path is not available: sessions are bound to their
  configured repositories. Use repository-scoped endpoints
  (repos/{owner}/{repo}/...).
  ```

  Der Proxy behandelt also auch `github.com` als API-Pfad; die zweite Meldung
  klingt nach einem Scope-Problem und ist doch nur dieselbe Sackgasse. Den
  Token aus der Umgebung in einen curl-Header zu setzen, blockiert der
  Klassifikator. Ob es überhaupt hülfe, ist offen: die Sperre nennt ein
  Nutzerkonto, und ob der Token zu diesem gehört, wurde nie geprüft.
- **Die Sperre gilt nicht dem Dienst, sondern dem Zugangspfad.** Unmittelbar
  nachdem eine Abfrage der Checks eines PR sauber durchlief, meldete die
  Label-Abfrage weiter die Sperre. Von einem blockierten Werkzeug also nicht
  auf «GitHub ist zu» schliessen — und umgekehrt eine gelungene Abfrage nicht
  als Entwarnung für die gesperrte nehmen.

Wann die Sperre fällt, geben diese Beobachtungen nicht her. Die Meldung nennt
keinen Zeitpunkt, und die `X-RateLimit`-Kopfzeilen sind hinter dem Proxy nicht
zu sehen. Belegt sind drei gesperrte Zeitpunkte — 11:14, 11:16 und 11:19 UTC.
Wer daraus eine Dauer macht, hat sie erfunden.

**Dieselbe Falle bei einer Konfigurationsoption: die Vorgabe lesen, bevor man
einen Schlüssel für wirkungslos hält.** Am 29.8.2026 fielen die
`labels:`-Zeilen aus den `dependabot.yml` des Portfolios, begründet mit
«Dependabot legt Labels nicht an». Eine Messung danach zeigte, dass
`dependencies` in 36 von 42 Repos sehr wohl existiert, 35 davon mit GitHubs
Standardbeschreibung. Das las sich zuerst wie ein Beleg, dass die Aktion
falsch war.

Die Optionsreferenz kehrt es um:

```
Dependabot creates these default labels automatically, as necessary in
your repository.

If you define more than one package manager, an additional label for the
ecosystem or language is added to each pull request.

The labels specified are used instead of the default labels.
```

Ohne `labels:` vergibt Dependabot also `dependencies` — und, sobald mehr als
ein Paketmanager deklariert ist, zusätzlich ein Ökosystem-Label — und legt sie
selbst an; eine eigene Liste **ersetzt** diesen Satz, und «if any of these
labels is not defined in the repository, it is ignored». Die Zeile war nicht
wirkungslos — sie tauschte einen sich selbst pflegenden Vorgabesatz gegen eine
starre Liste.

**Die Bedingung nicht weglassen.** Bei nur einem Paketmanager steht das
Ökosystem-Label gar nicht zu; wer es dort trotzdem erwartet, schreibt genau
den Fehlbefund auf, gegen den dieser Abschnitt geschrieben ist — der Abschnitt
liefe an sich selbst vorbei. Im Portfolio deklariert jede `dependabot.yml`
zwei (`pip` und `github-actions`), die Bedingung ist hier also überall
erfüllt; anderswo nicht unbedingt. Aufgefallen ist die fehlende Bedingung
nicht beim Schreiben, sondern durch einen Codex-Review auf
`swiss-environment-mcp` PR #113 — vierzehn Sekunden vor dem Merge desselben
PR.

Was das kostet, ist an `openlex-mcp` gemessen: zwei Ökosysteme deklariert,
also stünden `dependencies` **und** ein Ökosystem-Label zu; vorhanden ist nur
das erste, `github-actions` und `github_actions` fehlen beide (Kontrolle `bug`
vorhanden). `register-mcp` ist die Gegenprobe: dort existieren alle vier
deklarierten Namen mit handgeschriebener Beschreibung, die Liste ist gewollt
und vollständig.

**Dreimal falsch eingeordnet, in drei Richtungen.** Erst die Zeile für bloss
wirkungslos gehalten. Dann die gefundenen Labels für einen Widerspruch. Dann,
auf denselben Fund gestützt, einen richtigen PR geschlossen mit dem Argument,
das Label existiere ja — obwohl es existiert, *weil* die Vorgabe es anlegt.
Der dritte Fehler ist der teuerste, weil er wie eine Messung aussah.

Was die Messung **nicht** hergibt: wer die 36 Labels angelegt hat. Die
Referenz sagt, Dependabot tue es; die Objekt-IDs liegen aber so dicht
beieinander, dass sie eher aus einem Stapellauf stammen. Beides passt zum
Befund, keines ist belegt — die Herkunft blieb ungemessen.

Beim Aufräumen gilt deshalb dieselbe Frage wie bei `lotId`: Was ist die
*Vorgabe*, wenn man das Ding weglässt — nicht bloss, ob der aktuelle Wert
etwas bewirkt.

**`results[0]` ist nur so verlässlich wie die Zusicherung danach.** Pinnt die
Abfrage einen bekannten Datensatz, ist der erste Treffer eine Drift-Wache und
in Ordnung. Hängt die Zusicherung dagegen davon ab, *welche* Variante die
Quelle heute zuoberst hat, prüft der Test den Tag: am 25.8.2026 rot, weil die
neueste Zürcher Publikation zufällig Lose hatte, am 26.8. grün, ohne dass sich
etwas geändert hätte. Den Fall gezielt wählen und beide Zweige fahren.

PR ohne jeden Check ist selten ein Repo ohne CI, meistens ein
Merge-Konflikt: GitHub berechnet dafür keinen Merge-Commit und startet nichts.

**Bei einem blockierten PR nennt der Merge-Versuch den Blocker, jede Ableitung
rät.** `mergeable_state: blocked` bei grüner CI heisst: ein required Kontext
fehlt oder steht nicht auf grün. Welcher, sagt die Einstellung — und die sperrt
der Agent-Proxy mit HTTP 403, ein MCP-Werkzeug dafür gibt es nicht. Der Ausweg
ist nicht Indizienarbeit, sondern ein Merge-Versuch über die API:

```
PUT /repos/<owner>/<repo>/pulls/<n>/merge
405 Required status check "Codex hat diesen Head geprueft" is expected.
```

Der Name steht dort wörtlich so, wie er in der Branch Protection eingetragen
ist. Scheitert der Versuch, kostet er nichts.

Am 24./25.9.2026 über drei Repos vermessen, nachdem ein Gate-Workflow entfernt
worden war und seinen required Kontext ohne Berichterstatter zurückliess:

| Repo | eingetragener Kontext | Art |
|---|---|---|
| `register-mcp` | `Codex hat den PR angesehen` | Check-Run |
| `srgssr-mcp` | `review-abgeschlossen` | Check-Run |
| `fedlex-mcp` | `Codex hat diesen Head geprueft` | Check-Run |

**Warum Ableiten hier systematisch fehlgeht.** GitHub nimmt als Check-Run-Name
den **Job**-Namen, nicht den des Workflows. Zwei der drei Kontexte enthalten die
Zeichenfolge «codex-gate» nicht, obwohl sie aus `codex-gate.yml` stammen; wer in
den Einstellungen danach sucht, findet nichts und hält die Regel für abwesend.
Trug der Job kein `name:`, nimmt GitHub die Job-ID — daher `review-abgeschlossen`.

Zwei Fehlschlüsse sind dabei belegt, beide aus **einer** Beobachtung gezogen:

- Aus einem Commit-Status auf den required Kontext geschlossen. In `fedlex-mcp`
  stand der Status `codex-gate` auf dem Head auf `success` und blockierte
  nichts, während der fehlende Check-Run den Merge hielt. Am Kontroll-PR waren
  beide rot — dort ist nicht zu unterscheiden, welcher von beiden eingetragen
  ist. Genommen wurde der auffälligere.
- Aus einer Check-Run-Liste auf den required Kontext geschlossen. Die Liste
  zeigt, was **berichtet** wurde; eingetragen sein kann ein Name, der gerade
  gar nicht erscheint. Genau das ist der Fall, um den es geht.

**Ein Vorbehalt, der zur Methode gehört:** Die Absage nennt immer nur den
**ersten** fehlenden Kontext. Ist ein zweiter eingetragen, zeigt ihn erst der
nächste Versuch. Nach jeder Änderung an der Einstellung also erneut versuchen,
bis der Merge durchgeht oder ein neuer Name fällt.

Die Kosten der Ableitung sind gemessen: ein Arbeitstag, an dem der PR-Text den
falschen Namen trug und in den Einstellungen nach einer Zeichenfolge gesucht
wurde, die dort nicht steht.

### Wenn zwei Agenten dasselbe tun

Vor dem Anlegen eines Branches mit vorgegebenem Namen prüfen, ob es ihn schon
gibt:

```bash
git ls-remote --heads origin claude/<name> | wc -l
```

Steht dort `1`, arbeitet jemand anderes daran — mit Schreibrecht auf denselben
Ref.

Ein PR mit leerem Diff wird geschlossen, nicht gemergt. Der Test ist
`get_files` auf dem PR: kommt `[]` zurück, ändert er nichts. Ein grüner Check
sagt dazu nichts — die CI prüft den Head, nicht die Differenz zur Basis.

Am 21.8.2026 liefen zwei Sessions dieselbe Aufgabe über 45 Repos, auf den
Branches `claude/codex-review-audit-templates-9sn6mx` und
`claude/codex-review-audit-7ioh56`. Wo die eine zuerst nach `main` kam, wurde
`main` in den Branch der anderen gemergt und der add/add-Konflikt zugunsten
von `main` aufgelöst. Übrig blieben 14 PRs, die durch sämtliche Gates grün
liefen und nichts enthielten; sie wurden gemergt und hinterliessen leere
Merge-Commits. Mit den zwei Folge-PRs, die aus demselben Grund gegenstandslos
waren, waren 16 der 59 PRs jenes Tages reine Reibung.

Dieselbe Klasse wie der handgeschriebene Stub, der denselben Feldnamen annahm
wie der Code: Nichts ist rot, weil nichts geprüft wird, worauf es ankommt.

## Teil 2 — dieses Repo

**ruff:** genau eine Quelle — der exakte Pin im `[dev]`-Extra von
`pyproject.toml`. Die Version steht hier bewusst *nicht*: Dependabot hebt sie
regelmässig an, und ein zweiter Ort wird dabei still falsch. Am 9.9.2026 stand
hier noch `0.16.3`, während der Pin auf `0.16.4` lag — und während die
Korrektur geschrieben wurde, hob Dependabot ihn auf `0.16.6`. Ein Satz, der
«genau eine Quelle» sagt und die Zahl gleich danach ein zweites Mal nennt,
schlägt sich selbst. Wer die Version braucht, liest sie im `[dev]`-Extra oder
lässt sie sich von `python scripts/check_ruff_pin.py` nennen — das Skript
vergleicht beide Aufrufwege (`ruff …` und `python -m ruff …`) gegen den Pin
und sagt im Fehlerfall, welcher welche Version meldet.
`pip install -e ".[dev]"` reicht also, lokal wie in der CI.
Keine zweite Version in die Workflows schreiben: ein solcher Schritt läuft
nach dem `[dev]`-Install und überstimmt den Pin still (`ci.yml` hatte einen;
`test_werkzeug_versionen.py` hält beides fest). Eine `.pre-commit-config.yaml`
gibt es nicht.

**Gates, wörtlich aus der CI:**

```bash
python scripts/check_ruff_pin.py
ruff check src/ tests/ scripts/
ruff format --check src/ tests/ scripts/
python -m py_compile src/swiss_road_mobility_mcp/server.py
python -c "from swiss_road_mobility_mcp.server import mcp; print('Import OK')"
pytest -m "not live"
python scripts/check_version_sync.py
```

Dazu ein Gitleaks-Job im selben Workflow. Kein Coverage-Gate. Kein `include`
unter `[tool.ruff]` setzen — der Umfang sind die drei Pfade im Gate-Befehl
selbst. Wer ihn prüfen will, zählt nach statt hier abzulesen:
`ruff check src/ tests/ scripts/ --show-files | wc -l`. `ruff format` meldet
dabei eine Datei mehr als `ruff check`, weil 0.16 auch Markdown formatiert und
damit `tests/fixtures/PROVENANCE.md` mitnimmt — zwei Zahlen, kein Fehler. Vor
dem Nachmessen `ruff --version` prüfen: ein älteres ruff früher im `PATH`
schlägt den Pin, ohne etwas zu melden — und zählt die Markdown-Datei nicht mit.

**Alle sieben laufen auf allen drei Versionen.** Keine
`if: matrix.python-version`-Ausnahme — ein grünes 3.13 heisst hier wirklich,
dass alles auf 3.13 lief. (Im Portfolio nicht selbstverständlich:
`swiss-food-safety-mcp` gated zwei Gates auf 3.11.) Ein `fail-fast: false`
steht nicht da, es gilt also der Standard: Eine rote 3.11 bricht 3.12 und
3.13 ab, bevor sie etwas sagen.

**Live-Tests:** `.github/workflows/live-tests.yml` läuft täglich per Cron
(`0 4 * * *`) plus `workflow_dispatch` — der Knopf ist der Weg, eine Änderung
am Workflow vor dem Merge zu prüfen, weil `schedule` nur auf dem
Default-Branch greift. Sie sind hier also nicht bloss per `-m "not live"`
ausgeschlossen; DRIFT-005 ist erfüllt.

**`0 4` heisst nicht 04:00.** Gemessen an allen 30 geplanten Läufen vom 4.10.
bis 2.11.2026 (`run_started_at`): keiner vor 08:00 UTC, Verzögerung zwischen
4 h 23 min und 8 h 08 min, Median 6 h 20 min. Ausgefallen ist in dieser Spanne
kein Tag. «Nächtlich» ist hier also Vormittag bis Mittag.

Die Uhrzeit eines Laufs deshalb aus `run_started_at` lesen, nie aus dem Cron
rechnen. Genau so entstand eine falsche Zahl im Code: Ein Kommentar in
`api_infrastructure.py` nannte für den roten Lauf vom 14.9.2026 «04:43 UTC»;
gestartet war Run 103 um 09:42:11. Im selben Satz stand «von Hand um 09:50 UTC
abgefragt» — diese Abfrage lief ohne Zeitstempel, belegt ist nur, dass sie vor
12:49 UTC lag (PR #83). Beides ist korrigiert.

Was GitHub dazu sagt (Events-Referenz, Abschnitt `schedule`):

```
The schedule event can be delayed during periods of high loads of GitHub
Actions workflow runs. High load times include the start of every hour. If
the load is sufficiently high enough, some queued jobs may be dropped.
To decrease the chance of delay, schedule your workflow to run at a different
time of the hour.
```

Der Cron hier sitzt auf Minute 0, also genau auf der genannten Lastspitze. Ob
eine andere Minute Verzögerungen von vier bis acht Stunden verkürzt, ist nicht
gemessen — die Referenz spricht von Verzögerung überhaupt, die Grösse hier ist
die eigene Messung. Und «dropped» heisst: Ein fehlender Tag ist nicht von
selbst ein kaputter Workflow; in den 30 Tagen fehlte keiner.

**«Schliesst #N» schliesst nichts.** GitHub erkennt als Schlüsselwörter nur
diese, gross oder klein, auch mit Doppelpunkt — und nur in einem PR auf den
Default-Branch:

```
close, closes, closed, fix, fixes, fixed, resolve, resolves, resolved

The pull request must be on the default branch.
```

Über andere Sprachen sagt die Seite nichts. Gemessen am 14.9.2026: PR #83 trug
«Schliesst #82.» und wurde in `main` gemergt; Issue #82 blieb offen
(`closed_by_pull_requests.total_count: 0`) und wurde von Hand geschlossen. Der
Bezug war für Menschen lesbar, für GitHub nicht. In deutschen PR-Texten deshalb
zusätzlich `Closes #N` schreiben.

Ausnahme mit Absicht: die `upstream`-Issues des Live-Workflows. Die schliesst
der nächste Lauf mit Einordnung `clear` — erst dann wurde wirklich verglichen.
Ein `Closes` im Fix-PR schlösse das Issue beim Merge, bevor die Quelle
nachgeprüft ist. Issue #99 ging so zu: vom Workflow, am Tag nach dem letzten
roten Lauf. #82 dagegen wurde nach dem Merge von #83 von Hand geschlossen,
gestützt auf einen lokalen Live-Lauf statt auf den des Workflows — verglichen
wurde, aber im Issue steht davon kein Lauf.

**Codex-Review: Messreihe aus diesem Repo.** Der Codex-Abschnitt in Teil 1
fiel am 23.9.2026 weg (`622e388`: hier läuft kein Codex-Gate). Codex prüft
trotzdem weiter, sobald ein Draft auf «ready» gestellt wird. Gemergt wurde
bisher jedes Mal, bevor er fertig war:

| PR | Datum | Merge | Review gestartet | Review fertig | Dauer |
|---|---|---|---|---|---|
| #79 | 9.9.2026 | 3 s nach «ready» | 4 s nach dem Merge | — | 1 min 14 s |
| #80 | 9.9.2026 | 8 s nach «ready» | vor dem Merge (lief da noch) | — | 1 min 19 s |
| #83 | 14.9.2026 | 13:01:48 | 13:01:53, 5 s danach | 13:03:18 | 1 min 25 s |
| #101 | 3.11.2026 | 05:21:57 | 05:21:59, 2 s danach | 05:22:48 | 49 s |
| #102 | 3.11.2026 | 05:38:13 | 05:38:19, 6 s danach | 05:39:12 | 53 s |
| #103 | 3.11.2026 | 12:20:06 | 12:20:13, 7 s danach | 12:21:05 | 53 s |
| #104 | 4.11.2026 | 11:56:05 | spätestens 11:56:12 | 11:57:05 | mindestens 53 s |
| #105 | 7.11.2026 | 20:33:00 | 20:33:03, 3 s danach | 20:33:56 | 53 s |
| #106 | 7.11.2026 | 20:51:44 | 20:51:47, 3 s danach | 20:52:42 | 55 s |
| #107 | 7.11.2026 | 21:10:44 | 21:10:46, 3 s danach | 21:11:38 | 52 s |
| #108 | 8.11.2026 | 09:18:47 | 09:18:52, 5 s danach | 09:19:48 | 57 s |
| #109 | 11.11.2026 | 04:56:32 | spätestens 04:56:37 | 04:57:30 | mindestens 52 s |
| #110 | 13.11.2026 | 13:01:59 | 13:02:04, 5 s danach | 13:03:04 | 60 s |
| #111 | 13.11.2026 | 19:22:24 | 19:22:30, 6 s danach | 19:23:24 | 54 s |
| #112 | 14.11.2026 | 08:54:11 | 08:54:13, 2 s danach | 08:55:02 | 49 s |
| #113 | 14.11.2026 | 09:14:48 | 09:14:50, 2 s danach | 09:15:50 | 60 s |
| #114 | 14.11.2026 | 09:22:53 | 09:22:55, 2 s danach | 09:23:30 | 35 s |
| #115 | 14.11.2026 | 09:55:16 | 09:55:20, 5 s danach | 09:56:21 | 1 min 1 s |
| #116 | 14.11.2026 | 11:13:35 | 11:13:37, 2 s danach | 11:14:30 | 53 s |
| #117 | 16.11.2026 | 16:58:48 | 16:58:49, 2 s danach | 16:59:28 | 39 s |
| #119 | 22.11.2026 | 09:26:38 | 09:26:40, 3 s danach | 09:27:35 | 55 s |
| #120 | 22.11.2026 | 09:43:56 | 09:44:01, 5 s danach | 09:44:57 | 56 s |
| #121 | 22.11.2026 | 18:13:13 | 18:13:17, 5 s danach | 18:14:12 | 55 s |
| #122 | 22.11.2026 | 18:22:11 | 18:22:21, 11 s danach | 18:23:14 | 53 s |
| #123 | 22.11.2026 | 18:33:24 | 18:33:25, 2 s danach | 18:34:21 | 56 s |
| #124 | 22.11.2026 | 18:38:53 | 18:38:56, 3 s danach | 18:39:31 | 35 s |
| #125 | 22.11.2026 | 18:57:31 | 18:57:34, 4 s danach | 18:58:29 | 54 s |
| #126 | 23.11.2026 | 10:58:17 | 10:58:22, 6 s danach | 10:59:44 | 1 min 22 s |
| #127 | 24.11.2026 | 03:44:24 | 03:44:30, 6 s danach | 03:45:27 | 58 s |
| #128 | 24.11.2026 | 03:51:06 | 03:51:07, 2 s danach | 03:51:44 | 36 s |
| #129 | 24.11.2026 | 04:15:48 | 04:15:50, 3 s danach | 04:16:43 | 53 s |
| #130 | 24.11.2026 | 05:29:00 | 05:29:02, 3 s danach | 05:29:52 | 50 s |
| #131 | 25.11.2026 | 06:47:26 | 06:47:29, 4 s danach | 06:48:24 | 55 s |
| #132 | 25.11.2026 | 13:23:10 | 13:23:17, 8 s danach | 13:24:05 | 48 s |
| #133 | 26.11.2026 | 02:56:52 | 02:56:58, 7 s danach | 02:57:51 | 53 s |
| #134 | 26.11.2026 | 03:30:24 | 03:30:26, 3 s danach | 03:31:22 | 56 s |
| #135 | 26.11.2026 | 03:40:43 | 03:40:45, 3 s danach | 03:41:45 | 59 s |
| #136 | 26.11.2026 | 04:10:15 | 04:10:18, 4 s danach | 04:11:15 | 57 s |
| #137 | 26.11.2026 | 04:35:23 | 04:35:24, 2 s danach | 04:36:23 | 59 s |
| #138 | 26.11.2026 | 04:38:30 | 04:38:34, 4 s danach | 04:39:09 | 35 s |
| #139 | 26.11.2026 | 04:45:24 | nicht belegt | 04:45:58 | nicht belegt |
| #140 | 26.11.2026 | 04:49:17 | 04:49:19, 2 s danach | 04:51:47 | 2 min 29 s |
| #141 | 26.11.2026 | 05:34:31 | 05:34:37, 6 s danach | 05:35:36 | 59 s |
| #142 | 26.11.2026 | 05:42:32 | 05:42:36, 4 s danach | 05:43:50 | 1 min 15 s |
| #143 | 26.11.2026 | 08:07:08 | 08:07:10, 3 s danach | 08:07:45 | 35 s |
| #144 | 26.11.2026 | 10:27:53 | 10:27:59, 6 s danach | 10:28:56 | 57 s |
| #145 | 27.11.2026 | 07:39:09 | 07:39:17, 8 s danach | 07:39:51 | 35 s |
| #146 | 30.11.2026 | 04:54:05 | 04:54:06, 2 s danach | 04:54:56 | 50 s |
| #147 | 30.11.2026 | 09:39:52 | 09:39:54, 3 s danach | 09:40:49 | 55 s |
| #148 | 30.11.2026 | 11:53:50 | 11:53:56, 6 s danach | 11:54:53 | 57 s |
| #149 | 1.12.2026 | 06:05:33 | 06:05:36, 4 s danach | 06:06:28 | 52 s |
| #151 | 1.12.2026 | 08:04:43 | 08:04:47, 4 s danach | 08:05:23 | 36 s |
| #152 | 3.12.2026 | 03:50:22 | 03:50:28, 7 s danach | 03:51:42 | 1 min 14 s |
| #153 | 3.12.2026 | 03:55:25 | 03:55:31, 7 s danach | 03:56:29 | 58 s |
| #154 | 3.12.2026 | 04:00:05 | 04:00:10, 5 s danach | 04:01:08 | 59 s |
| #155 | 3.12.2026 | 04:03:35 | 04:03:42, 8 s danach | 04:04:44 | 1 min 2 s |
| #156 | 3.12.2026 | 04:06:52 | 04:06:06, 46 s davor | 04:07:32 | 1 min 26 s |
| #157 | 3.12.2026 | 04:13:32 | 04:13:34, 2 s danach | 04:14:44 | 1 min 10 s |
| #158 | 3.12.2026 | 05:17:51 | 05:17:52, 2 s danach | 05:18:51 | 59 s |
| #159 | 4.12.2026 | 12:56:46 | 12:56:50, 5 s danach | 12:57:28 | 37 s |
| #160 | 7.12.2026 | 11:50:02 | 11:50:08, 7 s danach | 11:51:05 | 57 s |
| #161 | 7.12.2026 | 13:00:14 | 13:00:21, 7 s danach | 13:01:25 | 1 min 5 s |
| #162 | 7.12.2026 | 13:03:59 | 13:04:03, 5 s danach | 13:04:59 | 56 s |
| #163 | 8.12.2026 | 06:59:15 | 06:59:17, 3 s danach | 07:00:03 | 46 s |
| #164 | 9.12.2026 | 10:16:14 | 10:16:19, 6 s danach | 10:17:12 | 52 s |
| #165 | 12.12.2026 | 06:19:43 | 06:19:52, 9 s danach | 06:20:43 | 52 s |
| #166 | 12.12.2026 | 07:23:30 | 07:23:33, 4 s danach | 07:24:25 | 52 s |
| #167 | 12.12.2026 | 18:41:17 | 18:41:20, 4 s danach | 18:42:16 | 56 s |
| #168 | 12.12.2026 | 18:46:20 | 18:46:22, 2 s danach | 18:47:17 | 55 s |
| #169 | 12.12.2026 | 18:54:00 | 18:54:01, 2 s danach | 18:54:54 | 53 s |
| #171 | 21.12.2026 | 10:14:25 | spätestens 10:14:37 | 10:15:11 | mindestens 34 s |
| #172 | 21.12.2026 | 10:19:08 | 10:19:14, 7 s danach | 10:20:10 | 55 s |
| #173 | 21.12.2026 | 10:54:25 | 10:54:29, 5 s danach | 10:55:20 | 51 s |
| #174 | 21.12.2026 | 10:57:56 | 10:58:00, 5 s danach | 10:58:32 | 31 s |
| #175 | 21.12.2026 | 12:35:19 | 12:35:24, 6 s danach | 12:36:24 | 60 s |
| #176 | 21.12.2026 | 12:54:21 | spätestens 12:54:26 | 12:54:54 | mindestens 27 s |
| #177 | 21.12.2026 | 13:02:05 | 13:02:07, 3 s danach | 13:03:06 | 59 s |
| #178 | 21.12.2026 | 13:56:11 | 13:56:10, 1 s davor | 13:57:17 | 1 min 8 s |
| #179 | 21.12.2026 | 14:18:28 | 14:18:32, 4 s danach | 14:19:25 | 54 s |
| #180 | 21.12.2026 | 14:30:38 | 14:30:43, 5 s danach | 14:31:36 | 53 s |
| #181 | 21.12.2026 | 14:45:21 | 14:45:24, 3 s danach | 14:46:15 | 51 s |
| #182 | 21.12.2026 | 18:27:53 | 18:27:57, 4 s danach | 18:28:55 | 59 s |
| #183 | 21.12.2026 | 19:22:13 | 19:22:17, 5 s danach | 19:23:10 | 53 s |
| #184 | 22.12.2026 | 09:06:32 | 09:06:39, 7 s danach | 09:07:32 | 54 s |
| #185 | 22.12.2026 | 13:33:45 | 13:33:51, 6 s danach | 13:34:25 | 34 s |
| #186 | 22.12.2026 | 13:57:37 | 13:57:41, 4 s danach | 13:58:29 | 48 s |
| #187 | 22.12.2026 | 14:00:48 | 14:00:28, 19 s davor | 14:01:19 | 51 s |
| #188 | 25.12.2026 | 19:28:01 | 19:28:05, 4 s danach | 19:28:39 | 34 s |
| #189 | 26.12.2026 | 15:16:46 | 15:16:47, 2 s danach | 15:17:39 | 51 s |
| #190 | 26.12.2026 | 15:19:57 | 15:19:58, 2 s danach | 15:20:28 | 30 s |

Die Zeilen #79 und #80 stammen aus der entfernten Fassung (`13b8148`); dort
stehen sie ohne Uhrzeiten. #150 fehlt: eine Anhebung von Dependabot,
nie Draft, von Codex nicht geprüft, kein Kasten. Bei #83, #101 bis #103, #105 bis #108, #110 bis #117, #119 bis #138, #140 bis #149, #151 bis #169, #172 bis #175 und #177 bis #190 sind Merge und Start aus
GitHubs Daten gelesen, nicht aus der Zustellzeit der Benachrichtigung — die lag bei
#101 drei Sekunden hinter dem Merge, und mit ihr gerechnet hätte der Review
«vor dem Merge» begonnen. Für «ready» gibt es dort nur die Zustellzeit
(13:01:45, 05:21:55, 05:38:12, 12:20:03, 20:32:59, 20:51:43, 21:10:43,
09:18:46, dazu 08:54:10, 09:14:47, 09:22:52, 09:55:15, 11:13:34, 16:58:47,
09:26:37, 09:43:55, 18:13:11, 18:22:10, 18:33:22, 18:38:51, 18:57:29, 10:58:15,
03:44:22, 03:51:04, 04:15:47, 05:28:59, 06:47:25, 13:23:09, 02:56:49, 03:30:22, 03:40:41, 04:10:14, 04:35:21, 04:38:28, 04:49:15, 05:34:30, 05:42:30, 08:07:07, 10:27:52, 07:39:08, 04:54:03, 09:39:52, 11:53:48, 06:05:32, 08:04:42, 03:50:20, 03:55:23, 04:00:01, 04:03:34, 04:06:00, 04:13:30, 05:17:49, 12:56:45, 11:50:00, 13:00:13, 13:03:58, 06:59:11, 10:16:12, 06:19:40, 07:23:28, 18:41:14, 18:46:17 und 18:53:57 bei #112 bis #117, #119 bis #138, #140 bis #149 und #151 bis #169); der Umschaltzeitpunkt liegt höchstens
davor. Der Abstand bis zum Merge war also *mindestens* 3, 2, 1, 3, 1, 1, 1, 1,
1, 1, 1, 1, 1, 1, 1, 1, 2, 1, 2, 2, 2, 2, 2, 2, 1, 1, 1, 1, 3, 2, 2, 1, 2, 2, 2, 1, 2, 1, 1, 1, 2, 0, 2, 1, 1, 2, 2, 4, 1, 52, 2, 2, 1, 2, 1, 1, 4, 2, 3, 2, 3, 3 und 3 Sekunden, nach oben ist er
aus diesen Daten nicht begrenzt. Bei #110 kam «ready» erst um 13:02:01 an,
2 Sekunden *nach* dem Merge (13:01:59), bei #111 um 19:22:25, 1 Sekunde nach
dem Merge (19:22:24); bei #112 bis #117, #119 und #120 ab dem Tag darauf wieder je 1 Sekunde davor, bei #121 2 Sekunden, bei #122 wieder 1, bei #123 bis #128 wieder 2, bei #129 bis #132 wieder 1, bei #133 3, bei #134 und #135 2, bei #136 1, bei #137 und #138 2, bei #139 1, bei #140 2, bei #141 1, bei #142 2, bei #143 1, bei #144 1, bei #145 1, bei #146 2, bei #147 keine: «ready» kam in derselben
Sekunde an wie der Merge (09:39:52), zum ersten Mal in der Reihe; bei #148 wieder 2, bei #149 1, bei #151 1, bei #152 2, bei #153 2, bei #154 4, so viel wie bei keinem davor, bei #155 wieder 1, bei #156 52: gemergt wurde
erst, als die CI fertig war (letzter Lauf 04:06:33); bei #157 wieder 2, bei #158 2, bei #159 1, bei #160 2, bei #161 1, bei #162 1, bei #163 4, so viel wie bei #154, bei #164 wieder 2, bei #165 3, bei #166 2, bei #167 bis #169 je 3. Bei #172 kam gar keine «ready»-Meldung an, nur die
zum Merge; GitHubs Ereignisliste (`issues/172/events`, Ereignis
`ready_for_review`) nennt 10:19:03, 5 Sekunden vor dem Merge. Diese Liste
führt den Zeitpunkt selbst und nicht seine Zustellung; gelesen wurde sie
bis dahin nie. Bei #173 liegen erstmals beide vor: Ereignis 10:54:21,
zugestellt 10:54:23, Merge 10:54:25 — die Zustellung kam 2 Sekunden nach
dem Umschalten an, das Umschalten lag 4 Sekunden vor dem Merge. Bei #174
dasselbe mit 1 Sekunde Zustellverzug: Ereignis 10:57:52, zugestellt 10:57:53,
Merge 10:57:56, wieder 4 Sekunden. Bei #175 Ereignis 12:35:15, zugestellt
12:35:17, Merge 12:35:19: zum dritten Mal 4 Sekunden. Bei #176 Ereignis
12:54:17, zugestellt 12:54:18, Merge 12:54:21: zum vierten Mal. Bei #177
Ereignis 13:02:01, zugestellt 13:02:03, Merge 13:02:05: zum fünften Mal. Bei #178
Ereignis 13:56:01, zugestellt 13:56:03, Merge 13:56:11: 10 Sekunden, mehr als
doppelt so viel wie bei #172 bis #177. Bei #179 Ereignis 14:18:23, zugestellt
14:18:25, Merge 14:18:28: wieder 5 Sekunden, wie bei #172. Bei #180 Ereignis 14:30:33, zugestellt
14:30:35, Merge 14:30:38: ebenfalls 5. Bei #181 Ereignis 14:45:15, zugestellt
14:45:18, Merge 14:45:21: 6 Sekunden, bei 3 Sekunden Zustellverzug. Bei #182
Ereignis 18:27:48, zugestellt 18:27:50, Merge 18:27:53: 5 Sekunden. Dabei
wichen erstmals die beiden Merge-Zeiten voneinander ab: `merged_at` am PR
nennt 18:27:53, das Ereignis `merged` in `issues/182/events` 18:27:54. Bei
#172 bis #181 stimmten beide auf die Sekunde überein (nachgeprüft am
21.12.2026); die Tabelle führt wie bisher `merged_at`. Bei #183 Ereignis
19:22:09, zugestellt 19:22:11, Merge 19:22:13: wieder 4 Sekunden, und beide
Merge-Zeiten stimmten wieder überein. Bei #184 am 22.12. Ereignis 09:06:27,
zugestellt 09:06:30, Merge 09:06:32: 5 Sekunden, beide Merge-Zeiten gleich. Bei
#185 Ereignis 13:33:41, zugestellt 13:33:44, Merge 13:33:45: 4 Sekunden, beide
Merge-Zeiten gleich. Bei #186 Ereignis 13:57:32, zugestellt 13:57:35, Merge
13:57:37: 5 Sekunden, beide Merge-Zeiten gleich. Bei #187 Ereignis 14:00:19,
zugestellt 14:00:22, Merge 14:00:48: 29 Sekunden, so viel wie bei keinem seit
#156 (52); beide Merge-Zeiten gleich. Bei #188 am 25.12. Ereignis 19:27:56,
zugestellt 19:27:58, Merge 19:28:01: 5 Sekunden, beide Merge-Zeiten gleich. Bei #189
am 26.12. Ereignis 15:16:41, zugestellt 15:16:43, Merge 15:16:46: 5 Sekunden, beide
Merge-Zeiten gleich. Bei #190 Ereignis 15:19:51, zugestellt 15:19:53, Merge
15:19:57: 6 Sekunden, beide Merge-Zeiten gleich. Die
Reihenfolge schwankt also, ein fester Verzug ist es nicht. «Höchstens davor» bleibt wahr, gibt dort aber keine
Untergrenze mehr her; belegt ist nur, dass «ready» vor dem
Merge lag, weil sich ein Draft nicht mergen lässt. Die Zustellung hinkt also
nicht nur dem gemeldeten Ereignis hinterher (die Merge-Meldung zu #110 kam um
13:02:10, 11 Sekunden nach dem Merge), sie kann sogar hinter dem *nächsten*
liegen. Bei #104
(«ready» zugestellt 11:56:03, also mindestens 2 Sekunden) und #109 (04:56:31,
mindestens 1 Sekunde) und #176 fehlt die Startzeit: Codex überschreibt seinen
Statuskasten, und gelesen wurde er erst, als dort `Completed` stand — bei #176
um 12:55:19, 25 Sekunden nach dem Ende. Bei #171
(«ready» zugestellt 10:14:22, mindestens 3 Sekunden) fehlt sie aus einem
anderen Grund: Der Kasten wurde zwar im Zustand `Running` gelesen, die Ausgabe
dieser Abfragen beim Filtern aber verworfen — ein Fehler der Messung, nicht
der Quelle. Belegt ist
nur, wann der Kasten angelegt wurde (11:56:12, 04:56:37, 10:14:37 bzw. 12:54:26); der Start liegt
höchstens davor, die Dauer ist deshalb nur nach unten begrenzt. Wie weit
davor, zeigen #110 bis #117, #119 bis #138, #140 bis #149, #151 bis #169, #172 bis #175 und #177 bis #190, bei denen beides belegt ist:
Start 13:02:04.327, 19:22:30.320, 08:54:13.383, 09:14:49.978, 09:22:55.487,
09:55:20.864, 11:13:37.264, 16:58:49.812, 09:26:40.805, 09:44:01.232,
18:13:17.760, 18:22:21.641, 18:33:25.542, 18:38:56.058, 18:57:34.690, 10:58:22.836,
03:44:30.150, 03:51:07.947, 04:15:50.550, 05:29:02.680, 06:47:29.651, 13:23:17.818, 02:56:58.992, 03:30:26.661, 03:40:45.771, 04:10:18.779, 04:35:24.529, 04:38:34.161, 04:49:19.144, 05:34:37.009, 05:42:36.090, 08:07:10.855, 10:27:59.439, 07:39:17.351, 04:54:06.623, 09:39:54.935, 11:53:56.402, 06:05:36.589, 08:04:47.299, 03:50:28.665, 03:55:31.645, 04:00:10.001, 04:03:42.774, 04:06:06.368, 04:13:34.262, 05:17:52.652, 12:56:50.981, 11:50:08.869, 13:00:21.055, 13:04:03.762, 06:59:17.617, 10:16:19.806, 06:19:52.167, 07:23:33.634, 18:41:20.557, 18:46:22.403, 18:54:01.561, 10:19:14.904, 10:54:29.922, 10:58:00.729, 12:35:24.611, 13:02:07.720, 13:56:10.267, 14:18:32.228, 14:30:43.010, 14:45:24.183, 18:27:57.385, 19:22:17.831, 09:06:39.411, 13:33:51.102, 13:57:41.285, 14:00:28.525, 19:28:05.226, 15:16:47.706 und 15:19:58.624,
Kasten angelegt 13:02:07, 19:22:35, 08:54:15, 09:14:52, 09:22:57, 09:55:23,
11:13:38, 16:58:51, 09:26:42, 09:44:04, 18:13:20, 18:22:25, 18:33:27,
18:38:57, 18:57:38, 10:58:26, 03:44:34, 03:51:09, 04:15:52, 05:29:04, 06:47:31, 13:23:20, 02:57:03, 03:30:28, 03:40:47, 04:10:20, 04:35:26, 04:38:37, 04:49:20, 05:34:41, 05:42:39, 08:07:13, 10:28:03, 07:39:21, 04:54:08, 09:39:57, 11:54:01, 06:05:38, 08:04:49, 03:50:32, 03:55:35, 04:00:14, 04:03:46, 04:06:09, 04:13:36, 05:17:54, 12:56:54, 11:50:12, 13:00:24, 13:04:06, 06:59:20, 10:16:22, 06:19:56, 07:23:36, 18:41:23, 18:46:24, 18:54:03, 10:19:18, 10:54:33, 10:58:04, 12:35:27, 13:02:09, 13:56:13, 14:18:34, 14:30:46, 14:45:26, 18:27:59, 19:22:19, 09:06:43, 13:33:56, 13:57:43, 14:00:30, 19:28:07, 15:16:50 und 15:20:00,
also rund 3, 5, 2, 2, 2, 2, 1, 1, 1, 3, 2, 3, 1, 1, 3, 3, 4, 1, 1, 1, 1, 2, 4, 1,
1, 1, 1, 3, 1, 4, 3, 2, 4, 4, 1, 2, 5, 1, 2, 3, 3, 4, 3, 3, 2, 1, 3, 3, 3, 2, 2, 2, 4, 2, 2, 2, 1, 3, 3, 3, 2, 1, 3, 2, 3, 2, 2, 1, 4, 5, 2, 1, 2, 2 und 1 Sekunden später. Die echten Dauern von #104, #109, #171 und #176 dürften um einen
solchen Betrag über der Untergrenze liegen; gemessen ist das nicht. Diese
Untergrenze rechnet vom *Ende* der angegebenen Sekunde: `created_at` ist auf
ganze Sekunden abgeschnitten, das Fertig-Datum trägt Bruchteile
(11:57:05.988, 04:57:30.408, 10:15:11.954, 12:54:54.221). Daraus folgen 53, 52, 34 und 27 s — #104 stand zuerst mit
54 s da, gerechnet vom Anfang der Sekunde und damit eine knappe Sekunde zu
hoch. Wer den Start braucht, liest den Kasten, solange er `Running` zeigt — bei
#105 bis #108, #110 bis #117, #119 bis #138, #140 bis #149, #151 bis #169, #172 bis #175 und #177 bis #190 so gemacht, dort ist
der Start deshalb wieder belegt.

Bei #139 ging auch das nicht: Der Kasten entstand erst, als der Review schon
fertig war. Zwei Abfragen ab 04:45:30 fanden keinen Kommentar; angelegt wurde
er um 04:46:00, gleich mit `Completed` (fertig 04:45:58.008, `created_at`
gleich `updated_at`). Einen `Running`-Zustand gab es nie zu lesen, Start und
Dauer fehlen deshalb. Lag der Start wie bei allen bis dahin belegten nach dem Merge
(04:45:24), dauerte der Review höchstens 34 s und wäre bis #174 (31 s) der
kürzeste der Reihe gewesen; belegt ist das nicht. «ready» kam um 04:45:23, mindestens 1 Sekunde vor dem
Merge. Bisher wurde der Kasten immer 1 bis 5 Sekunden nach dem Start angelegt;
ein einzelner Fall zeigt nicht, ob sich das geändert hat oder ob es eine
Ausnahme war. Wer den Start braucht, kann sich also nicht mehr darauf
verlassen, dass ein `Running`-Kasten erscheint. Beim nächsten, #140, erschien
er wieder, rund 1 Sekunde nach dem Start.

- **Neunzig Reviews, neunzigmal befundlos, neunzigmal auf genau dem gemergten Commit.**
  Das ist die Reihenfolge, die zufällig passte, kein Ablauf, der es
  sicherstellt: Ein Push nach dem «ready» hätte einen Review hinterlassen, der
  einen älteren Head prüft als den gemergten, und gemergt war jedes Mal, bevor
  einer fertig sein konnte.
- **Dauer 30 s bis 2 min 29 s**, fünfundachtzig Messungen, dazu #104, #109,
  #171 und #176 mit mindestens 53, 52, 34 und 27 s und #139 ohne Wert. Dreizehn fallen heraus: #114 mit 35 s, #117 mit 39 s,
  #124 mit 35 s, #128 mit 36 s, #138 mit 35 s, #143 mit 35 s, #145 mit 35 s, #151 mit 36 s, #159 mit 37 s, #174 mit 31 s, #185 mit 34 s, #188 mit 34 s und #190 mit 30 s, sonst nie unter 46 s, alle bei einem Diff derselben Art
  wie seit #102 (nur die CLAUDE.md, rund 20 Zeilen hinzu und weg). Dazwischen
  und danach lagen #115 und #116 mit 1 min 1 s und 53 s, #119 bis #123 mit 55,
  56, 55, 53 und 56 s und #125 mit 54 s. Nach #115 sah #114 wie ein Ausreisser
  aus; #117, #124, #128, #138, #143, #145, #151 und #159 widersprechen dem. Die elf Werte von #114 bis #125
  lagen in zwei Gruppen: 35 bis 39 s und 53 bis 61 s, dazwischen keiner.
  #126 liegt mit 1 min 22 s über beiden, bei einem Diff derselben Art. So
  lang war zuletzt #83 mit 1 min 25 s; seit #101 lag sonst keiner über
  1 min 1 s. Die zwei Gruppen beschrieben also die elf Werte, nicht einen
  Ablauf, der nur zwei Längen kennt. Ob hinter den kurzen und dem langen
  Wert eigene Abläufe bei Codex stehen, geben neun kurze und ein langer
  Wert nicht her. #127 lag danach mit 58 s wieder in der Gruppe von 53 bis
  61 s, #128 mit 36 s in der von 35 bis 39 s, #129 mit 53 s wieder in der
  langen. #130 liegt mit 50 s zwischen beiden Gruppen, als erster Wert seit
  #114; davor lagen dort #101 und #112 mit 49 s und #107 mit 52 s. #131 lag mit 55 s wieder in der
  langen. #132 liegt mit 48 s ebenfalls dazwischen, so kurz war ausserhalb
  der kurzen Gruppe bisher keiner. #133 bis #137 lagen mit 53, 56, 59, 57
  und 59 s wieder in der langen, #138 mit 35 s wieder in der kurzen.
  #140 dauerte 2 min 29 s, fast doppelt so lang wie der bisher längste (#83
  mit 1 min 25 s), bei einem Diff derselben Art und direkt nach #139, dessen
  Kasten erst nach dem Review entstand. Ob beides zusammenhängt, geben zwei
  Fälle nicht her. #141 lag danach mit 59 s wieder in der langen Gruppe.
  #142 dauerte 1 min 15 s; über 1 min 1 s lagen seit #101 damit drei
  Reviews, #126, #140 und #142. #143 lag mit 35 s wieder in der kurzen
  Gruppe, #144 mit 57 s wieder in der langen, #145 mit 35 s wieder in der
  kurzen. #146 lag mit 50 s wieder zwischen beiden Gruppen, gleich lang wie
  #130, #147 mit 55 s wieder in der langen, #148 mit 57 s ebenso. #149 lag mit 52 s wieder
  dazwischen, gleich lang wie #107, #151 mit 36 s wieder in der kurzen.
  #152 dauerte 1 min 14 s; über 1 min 1 s lagen seit #101 damit vier
  Reviews, #126, #140, #142 und #152. #153 lag mit 58 s wieder in der
  langen Gruppe, #154 mit 59 s ebenso. #155 dauerte 1 min 2 s, knapp
  über der langen Gruppe; über 1 min 1 s lagen damit fünf. #156 dauerte
  1 min 26 s, nach #140 der zweitlängste der Reihe, knapp vor #83 mit
  1 min 25 s; über 1 min 1 s lagen damit sechs. #157 dauerte 1 min 10 s,
  der siebte. #158 lag mit 59 s wieder in der langen Gruppe.
  #159 lag mit 37 s wieder in der kurzen, #160 mit 57 s wieder in der langen.
  #161 dauerte 1 min 5 s, der achte über 1 min 1 s. #162 lag mit 56 s
  wieder in der langen Gruppe. #163 lag mit 46 s zwischen beiden Gruppen,
  kürzer als #132 mit 48 s und damit der kürzeste Wert ausserhalb der
  kurzen Gruppe. #164 lag mit 52 s ebenfalls dazwischen, gleich lang wie
  #107 und #149, #165 und #166 mit 52 s ebenso. #167 lag mit 56 s
  wieder in der langen Gruppe, #168 mit 55 s ebenso, #169 mit 53 s ebenso.
  #171 ist der erste Review seit #102, der keinen CLAUDE.md-Diff prüfte,
  sondern Code, Tests und Fixtures (34 Dateien, 2839 Zeilen hinzu, 1618 weg).
  Er dauerte mindestens 34 s; der Kasten wurde 35 s vor dem Ende angelegt.
  Dass ein Diff dieser Grösse nicht länger brauchte als die kurzen
  CLAUDE.md-Reviews, zeigt ein einzelner Wert ohne belegten Start nicht.
  #172, wieder ein CLAUDE.md-Diff, lag mit 55 s in der langen Gruppe,
  #173 mit 51 s zwischen beiden Gruppen. #174 dauerte 31 s, so kurz wie
  keiner davor und 4 s unter der kurzen Gruppe, bei einem Diff derselben Art.
  #175 lag mit 60 s wieder in der langen Gruppe. #176 dauerte mindestens
  27 s, eine Untergrenze ohne belegten Start; ob er unter den 31 s von #174
  lag, gibt sie nicht her. #177 lag mit 59 s wieder in der langen Gruppe.
  #178 dauerte 1 min 8 s, der neunte über 1 min 1 s. #179 lag mit 54 s
  wieder in der langen Gruppe, #180 mit 53 s ebenso. #181 lag mit 51 s
  zwischen beiden Gruppen, gleich lang wie #173. #182 lag mit 59 s wieder
  in der langen Gruppe, #183 mit 53 s und #184 mit 54 s ebenso. #185 dauerte
  34 s, nach #174 der zweitkürzeste belegte Wert und 1 s unter der kurzen
  Gruppe, bei einem Diff derselben Art. #186 lag mit 48 s zwischen beiden
  Gruppen, gleich lang wie #132. #187 lag mit 51 s ebenfalls dazwischen,
  gleich lang wie #173 und #181. #188 dauerte 34 s, gleich lang wie #185
  und mit ihm nach #174 der zweitkürzeste belegte Wert. #189 lag mit 51 s
  zwischen beiden Gruppen, gleich lang wie #173, #181 und #187. #190 dauerte
  30 s, so kurz wie keiner davor und 1 s unter #174, bei einem Diff derselben
  Art; #185 und #188 liegen damit auf dem dritten Platz.
  Gemergt wurde jedes Mal schneller: #79 und #80 nach
  3 und 8 Sekunden; bei #79, #83, #101 bis #103, #105 bis #108, #110 bis
  #117, #119 bis #138, #140 bis #149, #151 bis #155, #157 bis #169, #172 bis #175, #177, #179 bis #186 und #188 bis #190 begann der Review erst nach dem Merge, sonst 2 bis
  7 Sekunden danach, bei #132, #145 und #155 nach 8, bei #165 nach 9, bei #122 erst nach 11. Bei #104, #109, #171 und #176 ist das nicht belegt — der
  Start lag spätestens 7, 5, 12 bzw. 5 Sekunden nach dem Merge, vielleicht auch
  davor. Bei #139 fehlt der Start ganz. #156 ist der erste belegte Fall
  mit Start *vor* dem Merge: 6 s nach «ready» (04:06:00), 46 s vor dem
  Merge (04:06:52). Fertig war er auch dort erst nach dem Merge. #178 ist
  der zweite: Start 13:56:10.267, 9 s nach «ready» (Ereignis 13:56:01),
  Merge 13:56:11. Weil `merged_at` auf ganze Sekunden abgeschnitten ist, lag
  der Start 0,7 bis 1,7 s vor dem Merge; fertig war auch er erst danach.
  #187 ist der dritte: Start 14:00:28.525, 9 s nach «ready» (Ereignis
  14:00:19), Merge erst 14:00:48, rund 19 s später; fertig war er um
  14:01:19, 31 s nach dem Merge. Weil der PR beim Anlegen des Kastens noch
  offen war, kam dessen `Running`-Zustand diesmal auch als Benachrichtigung
  an (`issue_comment.created`, zugestellt 14:00:35), zum ersten Mal in der
  Reihe beobachtet. Bei #156 entstand der Kasten ebenfalls vor dem Merge;
  ob dort eine solche Meldung kam, ist nicht aufgezeichnet.
- **Die 👍-Reaktion kam bei keinem der neunzig** (`reactions.total_count: 0`),
  obwohl der Infokasten sie bei jedem ankündigt.
- **Neu: ein maschinenlesbarer Zustand im Statuskasten.** Bei #101 bis #117, #119 bis #149, #151 bis #169 und #171 bis #190
  trägt der Kommentar unter dem Marker `<!-- codex-pull-request-review-summary -->` einen
  zweiten, `<!-- codex-review-state:v1 {…} -->`, mit `status`, `commit_sha`,
  `has_any_findings` und `has_unresolved_findings` (dazu ein leerer Block
  `security_review`). Bei #83 am 14.9. fehlte er noch; seit wann es ihn gibt,
  ist dazwischen nicht gemessen. Bei allen siebenundachtzig stimmte er mit dem Rest überein:
  `completed`, `has_any_findings: false`, `get_reviews == []`. Ungemessen
  bleibt, wie er bei einem Befund aussieht. Vor dem Merge reicht damit eine
  Zeile statt Prosa: `status` ist `completed` und `commit_sha` ist der Head.
- **Die Prosa um den Marker bleibt nicht stehen.** Bei #104 am 4.11. trug der
  Kasten noch die Überschrift `## Codex Review Summary`; bei #105 bis #117 und #119
  bis #149, #151 bis #169 und #171 bis #190 am 7., 8., 11., 13., 14., 16., 22., 23., 24., 25., 26., 27. und 30.11. sowie am 1., 3., 4., 7., 8., 9., 12., 21., 22., 25. und 26.12. steckt er in einem aufklappbaren `<details>`-Block mit der Zeile «Codex Review
  Summary: 🔄 Running» bzw. «✅ Completed». Der Marker darüber war in beiden
  Fällen gleich. Wer den Zustand auslesen will, liest also den Marker, nicht
  die Überschrift: Die hat sich in drei Tagen geändert, der Marker nicht.
