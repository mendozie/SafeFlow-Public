# Run SafeFlow locally

The client, analyst and research workspaces share a Django API and a PostgreSQL database. The sample accounts hold synthetic funds. Use a dedicated database on your own computer.

## Windows 11 x64 installer

Download [SafeFlow-Setup-x64.exe](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe) and run it under your Windows account. The installer includes Python, PostgreSQL, the bank interface, the worker and B179. Open **SafeFlow** from the Start menu and choose a password for the `demo` user. The launcher creates a private PostgreSQL instance, starts the worker and opens the bank in your default browser.

The `v0.1.0-beta.2` installer is unsigned. To verify the download, open PowerShell in the folder containing the EXE and compare the following command’s output with the published SHA-256 checksum. The release notes list the installation and upgrade checks for this build. [SHA-256 checksum](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe.sha256) · [Release notes and test results](https://github.com/mendozie/SafeFlow-Public/releases/tag/v0.1.0-beta.2)

```powershell
Get-FileHash -Algorithm SHA256 .\SafeFlow-Setup-x64.exe
```

With GitHub CLI installed, verify the installer’s build provenance with `gh attestation verify SafeFlow-Setup-x64.exe --repo mendozie/SafeFlow-Public`. To close self-registration on a Windows stand, set `SAFEFLOW_REGISTRATION_ENABLED=0` in the environment before starting the launcher.

Use **Открыть банк** to return to the bank and **Остановить стенд** to shut it down. If startup fails, **Открыть журнал** opens a local diagnostic log. To try B179, select the B179 checkbox, restart the stand and create a new financial sandbox.

Your profile lives in `%LOCALAPPDATA%\SafeFlow`. Windows protects the database credentials for the current Windows user. Close the SafeFlow window before running an update. Installing a newer version keeps the profile, and the launcher saves a database backup in its `backups` directory before an upgrade. Uninstalling the program leaves the profile available for a later installation.

## Before running from source

Use Python 3.14.10, Node.js 26.8.2 with npm, and PostgreSQL 18. Check Python with `py -3.14 --version` on Windows or `python3.14 --version` on Linux and macOS. Start PostgreSQL and check the remaining tools in the same terminal. If PowerShell blocks `npm.ps1`, use `npm.cmd` for the npm commands in this guide.

```sh
node --version
npm --version
psql --version
createuser --version
createdb --version
pg_isready -h 127.0.0.1
```

The default port is `5432`. For another port, for example `55432`, set `$env:PGPORT = '55432'` in PowerShell or `export PGPORT=55432` on Linux and macOS. Use the same setting in both backend terminals. Continue once `pg_isready` reports `accepting connections`.

## 1. Prepare PostgreSQL

With the server running, create a role and an empty database as a local PostgreSQL administrator. `createuser` prompts for the new role’s password. If this installation already has its own role and database, go straight to the connection check.

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Configure a [PostgreSQL password file](https://www.postgresql.org/docs/18/libpq-pgpass.html) for the application role. On Windows the default location is `%APPDATA%\postgresql\pgpass.conf`. On Linux and macOS it is `~/.pgpass` with file mode `0600`. Keep credentials outside the checkout. Verify the connection before continuing.

```sh
psql -X -w -h 127.0.0.1 -U safeflow -d safeflow_demo -c "SELECT current_database(), current_user, current_setting('server_version') AS server_version"
```

The result should show `safeflow_demo`, `safeflow` and server version `18.x`. To use another role, set `PGUSER` in each backend terminal and use it in the password file and commands above. Set `SAFEFLOW_DATABASE` to choose another dedicated database with a `safeflow_` prefix.

## 2. Install the backend

Use Python 3.14.10 for the source setup. From the repository root, create a virtual environment and activate it in each backend terminal.

```powershell
# Windows PowerShell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, run each Python command from the repository root with `.\.venv\Scripts\python.exe` in place of `python`.

```sh
# Linux or macOS
python3.14 -m venv .venv
. .venv/bin/activate
```

```sh
python -m pip install -r requirements.txt
python -m bank.demo init
```

Initialization applies migrations and asks for the password of the `demo` user. Choose a unique password of at least 10 characters. This account can open all three workspaces. Each of the four other seeded users receives a separate random password. To choose a password for one on first initialization, set the corresponding `SAFEFLOW_SEED_PASSWORD_ALICE`, `_BOB`, `_ANALYST` or `_RESEARCHER` variable (each name starts with `SAFEFLOW_SEED_PASSWORD`). The source launcher creates a signing key for this checkout in your user profile. The server and worker reuse the key on restart. On Windows, the key lives under `%LOCALAPPDATA%\SafeFlow-Source\installations`. On Linux and macOS, the launcher uses `$XDG_DATA_HOME/SafeFlow/installations` or `~/.local/share/SafeFlow/installations`.

After upgrading from a version that used `.local/demo-secret`, restart all backend processes and sign in again. The launcher leaves the old file in place and generates a new private key. Existing accounts, balances and passwords are preserved. For an explicitly configured key, set `SAFEFLOW_SECRET_KEY` to the same random value of at least 50 characters in every backend process.

When upgrading an older source installation, run `python -m bank.demo init` and enter its original shared password, including when you have since changed the password for `demo`. For unattended upgrades, pass the old value in `SAFEFLOW_LEGACY_SEED_PASSWORD`. The command rotates only matching passwords on the four other verified seeded accounts and reports the count. It preserves the current `demo` password, individual passwords, balances and history on every run. If the original shared password is unknown, the command cannot identify those hashes. An administrator can set each affected role's password interactively with Django's `changepassword` command using the same bank and settings.

The local bank accepts ten login submissions per 60 seconds and five registration submissions per 300 seconds, across all usernames and sessions. A full window returns HTTP 429 with the remaining wait in `Retry-After`. To close self-registration, set `SAFEFLOW_REGISTRATION_ENABLED=0` in the backend environment before starting the API. Read-only mode always closes registration.

The optional historical `BankLoginContextTests` and `BankAtoManualContractTests` run on an isolated, fresh database. To exercise their fixtures with the current browser session contract, keep the probe's original isolation parameters and use `--testrunner=scripts.phase4.origin_probe_runner.OriginProbeRunner`. The archived measurements describe the original sources.

## 3. Start the API, worker and interface

In the first backend terminal, from the repository root, run:

```sh
python -m bank.demo serve
```

In a second backend terminal, run:

```sh
python -m bank.demo worker
```

In a third terminal, use Node.js 26.8.2 and npm. Start from the repository root:

```sh
cd design/phase1/components
npm ci
npm run dev
```

Open [the interface](http://127.0.0.1:8790) and sign in as `demo`. From the client workspace, send a small transfer between the synthetic accounts. Open the analyst workspace and inspect the same transfer. The worker processes queued laboratory runs and scheduled actions. Stop each process with Ctrl+C. Restarting the three processes preserves the database.

The API listens on loopback at port 8000. Vite forwards requests under `/api` to that server. These development servers are intended for local use.

## Optional B179 financial sandbox

New financial sandboxes use the rules policy by default. To run the included B179 detector, set `SAFEFLOW_FINANCIAL_DEPLOYMENT` in the API and worker terminals **before** starting those processes. Use the same checkout and environment for both.

```powershell
$env:SAFEFLOW_FINANCIAL_DEPLOYMENT = 'artifacts/financial-policy/b179/deployment.json'
```

```sh
export SAFEFLOW_FINANCIAL_DEPLOYMENT=artifacts/financial-policy/b179/deployment.json
```

In the laboratory workspace, open the financial sandbox and run a scenario. Previously created worlds keep their recorded policy. The backend checks the native XGBoost model, its 179-feature schema, the source files used to produce those features and the pinned NumPy and XGBoost versions. Keep the line endings of those files as checked out by Git. The model was evaluated on synthetic data and missed the project's quality target. A fresh database contains no historical B179 cases.

The separate historical logistic Pipeline in the laboratory model list is optional. Its archived inputs and weights are not included. The interface shows this entry as unavailable on a fresh checkout. B179 runs independently in the financial sandbox.

## Verify the installation

The Django bank suite creates and drops a **separate disposable database**. Use a dedicated test role with the PostgreSQL `CREATEDB` privilege and set `PGUSER` to that role in the test terminal. Its password file entries must cover the maintenance database `postgres`, the application database and the test database on the same host and port. With the default application name, the test database is `test_safeflow_demo`. To use another unused name starting with `test_safeflow_`, set `SAFEFLOW_TEST_DATABASE`.

```sh
python -m bank.demo check
```

The check also runs detector unit tests and checks migrations. Tests for optional research packages require their own inputs. Frontend checks run from `design/phase1/components`:

```sh
npm run lint
npm test
npm run build
```
