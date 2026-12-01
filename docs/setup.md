# Run SafeFlow locally

The client, analyst and research workspaces share a Django API and a PostgreSQL database. The sample accounts hold synthetic funds. Use a dedicated database on your own computer.

## Windows 11 x64 installer

Download `SafeFlow-Setup-x64.exe` from GitHub Releases and run it under your Windows account. Open **SafeFlow** from the Start menu and choose a password for the `demo` user. The launcher creates a private PostgreSQL instance, starts the worker and opens the bank in your default browser. The installer and the lab work offline. The `v0.1.0-beta.1` installer is unsigned. [Windows releases and checksums](https://github.com/mendozie/SafeFlow-Public/releases)

Use **Открыть банк** to return to the bank and **Остановить стенд** to shut it down. If startup fails, **Открыть журнал** opens a local diagnostic log. To try B179, select the B179 checkbox, restart the stand and create a new financial sandbox.

Your profile lives in `%LOCALAPPDATA%\SafeFlow`. Windows protects the database credentials for the current Windows user. Close the SafeFlow window before running an update. Installing a newer version keeps the profile, and the launcher saves a database backup in its `backups` directory before an upgrade. Uninstalling the program leaves the profile available for a later installation.

The following steps apply to running SafeFlow from source.

## 1. Prepare PostgreSQL

Start a local PostgreSQL 18 server listening on loopback. With the PostgreSQL client tools on your PATH, create a role and an empty database. These commands connect as the local PostgreSQL administrator and prompt for the new role's password.

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Configure a [PostgreSQL password file](https://www.postgresql.org/docs/18/libpq-pgpass.html) for the application role. On Windows the default location is `%APPDATA%\postgresql\pgpass.conf`. On Linux and macOS it is `~/.pgpass` with file mode `0600`. Keep credentials outside the checkout. Verify the connection before continuing.

```sh
psql -h 127.0.0.1 -U safeflow -d safeflow_demo -w -c "select current_database()"
```

The API connects to `127.0.0.1:5432` as `safeflow`. For a different local port or role, set `PGPORT` or `PGUSER` in each backend terminal and use the same port and role in the password file. Set `SAFEFLOW_DATABASE` to choose another dedicated database with a `safeflow_` prefix.

## 2. Install the backend

Use Python 3.14. The checked runtime is Python 3.14.7. From the repository root, create a virtual environment and activate it in each backend terminal.

```powershell
# Windows PowerShell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

```sh
# Linux or macOS
python3.14 -m venv .venv
. .venv/bin/activate
```

```sh
python -m pip install -r requirements.txt
python -m bank.demo init
```

Initialization applies migrations and asks for a password for the synthetic users. Use a unique password of at least 10 characters. Sign in as `demo` to explore all three workspaces. Running `init` again preserves existing accounts, passwords and balances. The launcher creates a random Django signing key in the ignored `.local/demo-secret` on first initialization. Keep this file private. You can provide a persistent random `SAFEFLOW_SECRET_KEY` of at least 50 characters in the backend process environment instead.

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

The Django bank suite creates and drops a **separate disposable database**. For this check, use a dedicated local test role that has the PostgreSQL `CREATEDB` privilege. Supply its credentials through `PGUSER` and the password file. The default test database is `test_` followed by the application database name. Set `SAFEFLOW_TEST_DATABASE` to select an unused name starting with `test_safeflow_`.

```sh
python -m bank.demo check
```

The check also runs detector unit tests and checks migrations. Tests for optional research packages require their own inputs. Frontend checks run from `design/phase1/components`:

```sh
npm run lint
npm test
npm run build
```
