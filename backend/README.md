# NISHJAY backend (FastAPI + MySQL 8)

**Task 01B: infrastructure only.** This provides configuration, MySQL connectivity, SQLAlchemy models,
Alembic migrations, a synthetic-data seed command and health endpoints. It has **no
authentication, no authorization, no masking and no business/dashboard endpoints**. The frontend
does not call this backend yet.

Target: Windows 11 · Python 3.12.5 · MySQL Community Server 8.0.40.
Tested here on Linux with Python 3.12.5 and MySQL 8.0.46. **Not yet run on Windows.**

---

## Windows setup (PowerShell)

All commands run from the `backend` folder unless stated otherwise.

### 1. One-time MySQL setup

Open the MySQL client as an administrator account, for example:

```powershell
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p
```

Then run (choose your own strong password; do not reuse the root password):

```sql
CREATE DATABASE nishjay_dev  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE nishjay_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'nishjay_app'@'localhost' IDENTIFIED BY '<choose-a-strong-password>';
GRANT ALL PRIVILEGES ON nishjay_dev.*  TO 'nishjay_app'@'localhost';
GRANT ALL PRIVILEGES ON nishjay_test.* TO 'nishjay_app'@'localhost';
```

- `CREATE DATABASE` fails if the name already exists. That is intended: nothing is overwritten.
  If `nishjay_dev` or `nishjay_test` already exists and holds other data, pick new names and use them in `.env`.
- `nishjay_test` must stay **empty and dedicated**. The integration tests create and drop this
  project's tables in it, and they refuse to run if it contains any other tables.
- If you later see `Access denied ... @'127.0.0.1'`, also run
  `CREATE USER 'nishjay_app'@'127.0.0.1' IDENTIFIED BY '<same-password>';` and the two `GRANT`s for that host.

### 2. Python virtual environment

```powershell
cd backend
python --version                      # expect Python 3.12.x
python -m venv .venv
.venv\Scripts\Activate.ps1
```

If PowerShell blocks the activation script, allow it for **this window only**, then activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.venv\Scripts\Activate.ps1
```

Install the pinned dependencies into the venv (never globally):

```powershell
python -m pip install -r requirements.txt
python -m pip check                   # expect: No broken requirements found.
```

Every package in `requirements.txt` has a prebuilt Windows wheel for Python 3.12 (checked), so
no C compiler is needed.

### 3. Configuration

```powershell
Copy-Item .env.example .env
notepad .env                          # replace both CHANGE_ME values with your nishjay_app password
```

`.env` is git-ignored and excluded from archives. Percent-encode `@ : / ? # % &` in the password,
or choose a password without them.

### 4. Database migrations

```powershell
python -m alembic upgrade head        # creates the 8 tables in nishjay_dev
python -m alembic current             # expect: 0001 (head)
python -m alembic check               # expect: No new upgrade operations detected.
```

Preview the SQL without touching any database: `python -m alembic upgrade head --sql`.

Downgrading drops tables. `python -m alembic downgrade base` **refuses** if any table holds rows.
To really discard data (dev only, after a backup): `python -m alembic -x allow_data_loss=true downgrade base`.

### 5. Synthetic data (separate from migrations)

```powershell
python -m app.seed --dry-run          # shows row counts, writes nothing
python -m app.seed                    # inserts ~2,270 fictional rows in one transaction
```

The seed command never overwrites. It refuses when tables already contain data (exit code 3), when
the schema is not migrated (exit code 4), or when `APP_ENV=production`. Options: `--customers N`
(8-2000) and `--random-seed S`.

### 6. Tests

```powershell
python -m pytest                      # unit tests + MySQL tests if TEST_DATABASE_URL is set
python -m pytest --require-mysql      # same, but FAIL instead of skip if MySQL is not configured
python -m pytest -m "not mysql"       # unit tests only (no database needed)
```

If MySQL tests are skipped, pytest prints `MySQL INTEGRATION TESTS NOT RUN` and the reason.

### 7. Run the API

```powershell
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --reload
```

Then open <http://127.0.0.1:8000/health>, <http://127.0.0.1:8000/health/db> and
<http://127.0.0.1:8000/docs>, or in PowerShell: `Invoke-RestMethod http://127.0.0.1:8000/health/db`.

The frontend (`npm run dev` in the project root) runs separately on <http://localhost:5173>.

### Troubleshooting

| Symptom | Likely cause |
|---|---|
| `/health/db` → `unreachable`, `error_type: OperationalError` | MySQL service stopped (`Get-Service MySQL80`), wrong password, or wrong host/port in `.env` |
| `RuntimeError: 'cryptography' package is required` | Dependencies not installed in the active venv (MySQL 8 uses `caching_sha2_password`) |
| `DATABASE_URL must use the 'mysql+pymysql' driver` | The URL must start with `mysql+pymysql://` |
| `TEST_DATABASE_URL database name must end with '_test'` | Safety rule. Point it at `nishjay_test` |
| `Refusing to seed: tables already contain data` | Intended. The seed is insert-only |

---

## Layout

```
backend/
├─ app/
│  ├─ main.py               create_app() factory: CORS, routers, lifespan
│  ├─ core/config.py        Settings (env + .env), validation, secret-safe helpers
│  ├─ db/base.py            DeclarativeBase, naming convention, PII tagging, enum helper
│  ├─ db/session.py         lazy engine, session scope (rollback/close), connectivity check
│  ├─ api/deps.py           get_db / settings / database dependencies
│  ├─ api/routes/health.py  GET /health, GET /health/db
│  ├─ schemas/health.py     response models
│  ├─ models/               Role, User, Customer, Transaction, SupportTicket, Loan, KycDocument, CrmNote
│  └─ seed/                 synthetic generator (pure) + insert-only loader + CLI
├─ alembic/                 env.py, versions/20261028_0001_initial_schema.py
├─ tests/                   unit tests + tests/mysql (integration, marker "mysql")
├─ alembic.ini · pytest.ini · requirements.in · requirements.txt · .env.example
```
