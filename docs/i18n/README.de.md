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
  <a href="#demo"><kbd>Demo erkunden</kbd></a> &nbsp;
  <a href="#results"><kbd>Ergebnisse</kbd></a>
</p>

Führe eine Testüberweisung durch, verfolge den Geldfluss und öffne dieselbe Zahlung in der Analyseansicht. Im Labor kannst du synthetische Zahlungsfolgen wiedergeben und prüfen, welche Zahlungen der Detektor markiert.

![Kundenansicht mit Kontostand, Empfängern und Überweisungsverlauf](../../docs/media/client.png)

<a id="demo"></a>

## Eine Überweisung verfolgen

Melde dich als `demo` an. Die Benutzeroberfläche ist auf Russisch.

1. Öffne «Мой банк» (Kundenansicht), wähle einen Empfänger und überweise einen kleinen Betrag. Nach der Ausführung ist ein Beleg verfügbar. Ist eine Bestätigung erforderlich, bleibt der Betrag reserviert.
2. Suche unter «Аналитик» (Analyse) nach dem Namen des Empfängers und wähle die Überweisung mit dem passenden Betrag. Die Detailansicht zeigt den Zahlungsstatus, die zum Prüfzeitpunkt verfügbaren Informationen und die bisherigen Aktionen.
3. Wähle unter «Лаборатория» (Labor) ein Szenario und starte eine kurze Serie. Vergleiche gespeicherte Ergebnisse und untersuche einzelne Ereignisse.

![Liste der Zahlungen in der Analyseansicht](../../docs/media/analysis.png)

<a id="start"></a>

## Lokal starten

**Windows 11 x64.** Lade `SafeFlow-Setup-x64.exe` von GitHub Releases herunter. Installiere SafeFlow für dein Windows-Konto und öffne es über das Startmenü. Lege beim ersten Start ein Passwort für `demo` fest. SafeFlow richtet eine eigene PostgreSQL-Datenbank ein und öffnet die Bank im Browser. Installation und Betrieb sind offline möglich. Die erste Beta ist unsigniert. [Windows-Downloads und SHA-256-Prüfsummen](https://github.com/mendozie/SafeFlow-Public/releases)

**Aus dem Quellcode starten**

Du brauchst Python 3.14, Node.js 26.8.2 mit npm und PostgreSQL 18. Starte PostgreSQL auf deinem Rechner. Lege als PostgreSQL-Administrator eine eigene Rolle und eine leere Datenbank an. `createuser` fragt das Passwort der Rolle ab.

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Trage das Passwort für `127.0.0.1:5432`, die Datenbank `safeflow_demo` und den Benutzer `safeflow` in die PostgreSQL-Passwortdatei ein. Erstelle im Stammverzeichnis des Repositorys eine virtuelle Umgebung und aktiviere sie. [Format der Passwortdatei](https://www.postgresql.org/docs/18/libpq-pgpass.html)

**Windows (PowerShell)**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Linux / macOS**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
```

Installiere die Pakete. Wähle bei der Initialisierung ein separates Passwort mit mindestens 10 Zeichen für die Demokonten.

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

Öffne nach dem Start [SafeFlow](http://127.0.0.1:8790/). [Datenbankeinrichtung, Ports, B179 und Installationstests](../../docs/setup.md)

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
