<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../../docs/media/safeflow-mark-dark.svg">
    <img src="../../docs/media/safeflow-mark.svg" width="72" height="72" alt="SafeFlow">
  </picture>
</p>

<h1 align="center">SafeFlow</h1>
<p align="center"><strong>Labor für Betrugserkennung mit einer simulierten Banking-App</strong></p>
<p align="center"><a href="../../README.md">Русский</a> · <a href="README.en.md">English</a> · <a href="README.zh.md">简体中文</a> · <a href="README.es.md">Español</a> · <b>Deutsch</b> · <a href="README.fr.md">Français</a></p>
<p align="center">
  <a href="https://github.com/mendozie/SafeFlow-Public/releases"><kbd>Für Windows herunterladen</kbd></a> &nbsp;
  <a href="#start"><kbd>Lokal starten</kbd></a> &nbsp;
  <a href="https://mendozie.github.io/SafeFlow-Public/"><kbd>Demo erkunden</kbd></a> &nbsp;
  <a href="#results"><kbd>Ergebnisse</kbd></a>
</p>

Führe eine Testüberweisung durch, verfolge den Geldfluss und öffne dieselbe Zahlung in der Analyseansicht. Im Labor kannst du synthetische Zahlungsfolgen wiedergeben und prüfen, welche Zahlungen der Detektor markiert.

![Kundenansicht mit Kontostand, Empfängern und Überweisungsverlauf](../../docs/media/client.png)

<a id="demo"></a>

## Eine Überweisung verfolgen

Öffne in der [Browser-Demo](https://mendozie.github.io/SafeFlow-Public/) «Переводы» (Überweisungen), wähle einen Empfänger und überweise einen Testbetrag. Vom Beleg gelangst du zur selben Zahlung in der Analyseansicht. Dort siehst du den Grund für die Entscheidung. Du kannst auch die Kreditkartenabrechnung ansehen oder im Labor die Detektoren vergleichen. Eine Anmeldung ist nicht nötig. Beim Neuladen wird die Demo zurückgesetzt.

Für die folgenden Schritte auf deiner lokalen Installation meldest du dich als `demo` an. Die Benutzeroberfläche ist auf Russisch.

1. Öffne «Мой банк» (Kundenansicht), wähle einen Empfänger und überweise einen kleinen Betrag. Nach der Ausführung ist ein Beleg verfügbar. Ist eine Bestätigung erforderlich, bleibt der Betrag reserviert.
2. Suche unter «Аналитик» (Analyse) nach dem Namen des Empfängers und wähle die Überweisung mit dem passenden Betrag. Die Detailansicht zeigt den Zahlungsstatus, die zum Prüfzeitpunkt verfügbaren Informationen und die bisherigen Aktionen.
3. Wähle unter «Лаборатория» (Labor) ein Szenario und starte eine kurze Serie. Vergleiche gespeicherte Ergebnisse und untersuche einzelne Ereignisse.

![Liste der Zahlungen in der Analyseansicht](../../docs/media/analysis.png)

<a id="start"></a>

## Lokal starten

**Windows 11 x64.** Lade [SafeFlow-Setup-x64.exe](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe) herunter und führe die Datei mit deinem Windows-Konto aus. Python, PostgreSQL und die Bankoberfläche sind enthalten. Öffne SafeFlow im Startmenü und lege ein Passwort für `demo` fest. SafeFlow richtet die Datenbank ein und öffnet die Bank im Browser. Die Beta `v0.1.0-beta.2` hat keine digitale Signatur. [Versionshinweise](https://github.com/mendozie/SafeFlow-Public/releases/tag/v0.1.0-beta.2) · [SHA-256-Prüfsumme](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe.sha256)

Mit «Остановить стенд» beendest du das Labor. Der Verlauf bleibt unter `%LOCALAPPDATA%\SafeFlow` gespeichert. Schließe vor einem Update das SafeFlow-Fenster. Um B179 auszuprobieren, aktiviere die Option im Startfenster, starte das Labor neu und erstelle eine neue Finanz-Sandbox.

**Aus dem Quellcode starten**

Du brauchst Python 3.14.10, Node.js 26.8.2 mit npm und PostgreSQL 18. Prüfe Python unter Windows mit `py -3.14 --version`, unter Linux und macOS mit `python3.14 --version`.

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

Starte PostgreSQL und prüfe die Werkzeuge im selben Terminal. Falls PowerShell `npm.ps1` blockiert, verwende `npm.cmd`.

```sh
node --version
npm --version
psql --version
createuser --version
createdb --version
pg_isready -h 127.0.0.1
```

Sobald `pg_isready` die Meldung `accepting connections` ausgibt, lege als PostgreSQL-Administrator eine Rolle und eine leere Datenbank an. Verwendest du einen anderen Port als `5432`, setze `PGPORT` in diesem Terminal und in beiden Backend-Terminals. `createuser` fragt nach dem Passwort für die neue Rolle.

Wenn Rolle und Datenbank für das Labor bereits vorhanden sind, prüfe direkt die Verbindung wie unten beschrieben.

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Trage das Passwort für den Host `127.0.0.1`, deinen Port, die Datenbank `safeflow_demo` und die Rolle `safeflow` in die [PostgreSQL-Passwortdatei](https://www.postgresql.org/docs/18/libpq-pgpass.html) ein. Prüfe, ob die Verbindung ohne Passwortabfrage zustande kommt.

```sh
psql -X -w -h 127.0.0.1 -U safeflow -d safeflow_demo -c "SELECT current_database(), current_user, current_setting('server_version') AS server_version"
```

Die Ausgabe sollte `safeflow_demo`, `safeflow` und die Serverversion `18.x` zeigen. Erstelle dann im Stammverzeichnis des Repositorys eine virtuelle Umgebung und aktiviere sie.

**Windows (PowerShell)**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Falls PowerShell die Aktivierung blockiert, verwende in beiden Backend-Terminals `.\.venv\Scripts\python.exe` anstelle von `python`.

**Linux / macOS**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
```

Installiere die Pakete. Wähle bei der Initialisierung ein Passwort mit mindestens 10 Zeichen für `demo`. Die übrigen Konten erhalten jeweils ein zufälliges Passwort.

```sh
python -m pip install -r requirements.txt
python -m bank.demo init
```

Öffne drei Terminals im Stammverzeichnis. Aktiviere in den ersten beiden dieselbe virtuelle Umgebung.

| Terminal | Befehl |
| --- | --- |
| 1 · API | `python -m bank.demo serve` |
| 2 · Worker | `python -m bank.demo worker` |
| 3 · Weboberfläche | `cd design/phase1/components` → `npm ci` → `npm run dev` |

Öffne nach dem Start [SafeFlow](http://127.0.0.1:8790/). [Datenbankeinrichtung, Ports, B179 und Installationstests (Englisch)](../../docs/setup.md)

<a id="results"></a>

## Ergebnisse des Experiments

Neue Finanzsandboxes verwenden standardmäßig Regeln. Optional lässt sich B179 aktivieren, ein XGBoost-Modell mit 179 Merkmalen aus dem Ereignisverlauf vor dem Zahlungsversuch. Im dokumentierten synthetischen Experiment hielt B179 die Grenzwerte für unnötige Prüfungen in allen 18 Pflichtgruppen ein. Keine Gruppe erfüllte sämtliche Erkennungskriterien. Sechs Gruppen wiederholten die Ausgangsbedingung exakt. Die Erkennungsleistung bei einer realen Bank wurde nicht gemessen. [Experimentdaten (JSON)](../../docs/phase4/NR03_EVENT_WORLD_V2_RESULT.json)

## Orientierung im Repository

- [Bankvorgänge und API](../../bank/)
- [Generator, Merkmale und Metriken](../../safeflow/)
- [Kundenansicht, Analyse und Labor](../../design/phase1/components/src/workspace/)
- [Tests](../../tests/)

- [Architektur und Codeübersicht (Russisch)](../../docs/architecture.md)
- [Methodik und Versuchsergebnisse (Russisch)](../../docs/phase4/README.md)
- [Sicherheitslücke melden](../../SECURITY.md)

© mendozie · [Softwarelizenz (Apache 2.0)](../../LICENSE) · [Hinweise zu Drittanbietern](../../THIRD_PARTY_NOTICES.md)
