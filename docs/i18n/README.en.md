<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../../docs/media/safeflow-mark-dark.svg">
    <img src="../../docs/media/safeflow-mark.svg" width="72" height="72" alt="SafeFlow">
  </picture>
</p>

<h1 align="center">SafeFlow</h1>
<p align="center"><strong>Fraud detection lab with a simulated mobile bank</strong></p>
<p align="center"><a href="../../README.md">Русский</a> · <b>English</b> · <a href="README.zh.md">简体中文</a> · <a href="README.es.md">Español</a> · <a href="README.de.md">Deutsch</a> · <a href="README.fr.md">Français</a></p>
<p align="center">
  <a href="https://github.com/mendozie/SafeFlow-Public/releases"><kbd>Download for Windows</kbd></a> &nbsp;
  <a href="#start"><kbd>Run locally</kbd></a> &nbsp;
  <a href="#demo"><kbd>Try the demo</kbd></a> &nbsp;
  <a href="#results"><kbd>Results</kbd></a>
</p>

Send a test transfer, follow the funds, then inspect the same payment in the analyst workspace. The lab lets you replay synthetic traffic and see which payments a detector flags.

![Client workspace with the balance, recipients and transfer history](../../docs/media/client.png)

<a id="demo"></a>

## Follow a transfer

Sign in as `demo`. The application interface is in Russian.

1. Open «Мой банк» (Client), choose a recipient and send a small amount. A settled payment has a receipt. A payment awaiting confirmation keeps the amount in reserve.
2. In «Аналитик» (Analyst), search for the recipient by name and open the transfer with the matching amount. Open its record to inspect the payment state, evidence available at assessment time and action history.
3. Open «Лаборатория» (Lab), choose a scenario and run a short series. Compare saved runs and inspect individual events.

![Payment queue in the analyst workspace](../../docs/media/analysis.png)

<a id="start"></a>

## Run locally

**Windows 11 x64.** Download `SafeFlow-Setup-x64.exe` from GitHub Releases. Install it for your Windows account and open SafeFlow from the Start menu. Choose a password for `demo` on first launch. SafeFlow prepares its own PostgreSQL database and opens the bank in your browser. The installer and the lab work offline. The first beta is unsigned. [Windows releases and SHA-256 checksums](https://github.com/mendozie/SafeFlow-Public/releases)

**Run from source**

Install Python 3.14, Node.js 26.8.2 with npm, and PostgreSQL 18. Start PostgreSQL on your computer. As a PostgreSQL administrator, create a dedicated role and an empty database. `createuser` prompts for the role password.

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Put the role password in the PostgreSQL password file for `127.0.0.1:5432`, database `safeflow_demo` and user `safeflow`. Create and activate a virtual environment at the repository root. [Password file format](https://www.postgresql.org/docs/18/libpq-pgpass.html)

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

Install the packages and choose a separate password of at least 10 characters for the demo accounts when prompted.

```sh
python -m pip install -r requirements.txt
python -m bank.demo init
```

Open three terminals at the repository root. Activate the same virtual environment in the first two.

| Terminal | Command |
| --- | --- |
| 1 · API | `python -m bank.demo serve` |
| 2 · Worker | `python -m bank.demo worker` |
| 3 · Web interface | `cd design/phase1/components` → `npm ci` → `npm run dev` |

Once the services are running, open [SafeFlow](http://127.0.0.1:8790/). [Database setup, port overrides, B179 and installation checks](../../docs/setup.md)

<a id="results"></a>

## What the experiment found

New financial sandboxes use rules by default. You can also enable B179, an XGBoost model with 179 features derived from events preceding the payment attempt. In the recorded synthetic experiment, B179 met the limits on unnecessary checks in all 18 required groups. None met all detection criteria. Six groups repeated the baseline condition exactly. Performance at a real bank has not been measured. [Experiment data (JSON)](../../docs/phase4/NR03_EVENT_WORLD_V2_RESULT.json)

## Explore the code

- [Banking operations and API](../../bank/)
- [Generator, features and metrics](../../safeflow/)
- [Client, analyst and lab interfaces](../../design/phase1/components/src/workspace/)
- [Tests](../../tests/)

- [Architecture and code map (Russian)](../../docs/architecture.md)
- [Methods and research results (Russian)](../../docs/phase4/README.md)
- [Report a vulnerability](../../SECURITY.md)

© mendozie · [Code license (Apache 2.0)](../../LICENSE) · [Third-party notices](../../THIRD_PARTY_NOTICES.md)
