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
  <a href="https://mendozie.github.io/SafeFlow-Public/"><kbd>Try the demo</kbd></a> &nbsp;
  <a href="#results"><kbd>Results</kbd></a>
</p>

Send a test transfer, follow the funds, then inspect the same payment in the analyst workspace. The lab lets you replay synthetic traffic and see which payments a detector flags.

![Client workspace with the balance, recipients and transfer history](../../docs/media/client.png)

<a id="demo"></a>

## Follow a transfer

In the [browser demo](https://mendozie.github.io/SafeFlow-Public/), open «Переводы» (Transfers), choose a recipient and send a test payment. The receipt links to the same payment in the analyst workspace, where you can see why it was approved or held. You can also view the credit card statement or compare detectors in the lab. No account is needed. Reloading the page resets the demo.

To follow a transfer on your own installation, sign in as `demo`. The interface is in Russian.

1. Open «Мой банк» (Client), choose a recipient and send a small amount. A settled payment has a receipt. A payment awaiting confirmation keeps the amount in reserve.
2. In «Аналитик» (Analyst), search for the recipient by name and open the transfer with the matching amount. Open its record to inspect the payment state, evidence available at assessment time and action history.
3. Open «Лаборатория» (Lab), choose a scenario and run a short series. Compare saved runs and inspect individual events.

![Payment queue in the analyst workspace](../../docs/media/analysis.png)

<a id="start"></a>

## Run locally

**Windows 11 x64.** Download [SafeFlow-Setup-x64.exe](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe) and run it under your Windows account. The installer includes Python, PostgreSQL and the bank interface. Open SafeFlow from the Start menu and choose a password for `demo`. The launcher prepares the database and opens the bank in your browser. Beta `v0.1.0-beta.2` is unsigned. [Release notes](https://github.com/mendozie/SafeFlow-Public/releases/tag/v0.1.0-beta.2) · [SHA-256 checksum](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe.sha256)

Use «Остановить стенд» (Stop the lab) to shut down. Your history is kept in `%LOCALAPPDATA%\SafeFlow`. Close the SafeFlow window before updating. To try B179, select it in the launcher, restart the lab and create a new financial sandbox.

**Run from source**

Use Python 3.14.10, Node.js 26.8.2 with npm, and PostgreSQL 18. Check Python with `py -3.14 --version` on Windows or `python3.14 --version` on Linux and macOS.

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

Start PostgreSQL and check the tools in the same terminal. If PowerShell blocks `npm.ps1`, use `npm.cmd`.

```sh
node --version
npm --version
psql --version
createuser --version
createdb --version
pg_isready -h 127.0.0.1
```

Once `pg_isready` reports `accepting connections`, create a role and an empty database as a PostgreSQL administrator. If you use a port other than `5432`, set `PGPORT` in this terminal and both backend terminals. `createuser` prompts for the new role’s password.

If the role and database already exist for this lab, continue with the connection check below.

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Save the password for host `127.0.0.1`, your port, database `safeflow_demo` and role `safeflow` in the [PostgreSQL password file](https://www.postgresql.org/docs/18/libpq-pgpass.html). Check that you can connect without a password prompt.

```sh
psql -X -w -h 127.0.0.1 -U safeflow -d safeflow_demo -c "SELECT current_database(), current_user, current_setting('server_version') AS server_version"
```

The output should show `safeflow_demo`, `safeflow` and server version `18.x`. Then create and activate a virtual environment at the repository root.

**Windows (PowerShell)**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` instead of `python` in each backend terminal.

**Linux / macOS**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
```

Install the packages and choose a password of at least 10 characters for `demo` when prompted. The other accounts receive separate random passwords.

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
