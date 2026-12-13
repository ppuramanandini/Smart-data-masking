#!/usr/bin/env python3
"""
Import the nine CSV files from B1_Smart_Data_Masking_PII_v1.0.zip into
the existing NISHJAY MySQL database.

This is a DATA VIEWER import, not an application/workflow migration:
- Keeps the exact source table names, CSV column names, and source row data.
- Does not create foreign keys between the nine imported tables.
- Renames only existing source-named banking tables to timestamped legacy_*
  names; missing source tables are created fresh.
- MySQL retargets existing foreign keys to renamed legacy tables, preserving
  old workflow records and their original data.
- Does not import users.csv.
- Does not change users, roles, policies, audit logs, notifications, or other
  application tables.

DEFAULT: preflight only. Use --execute to make changes.

IMPORTANT:
Importing data cannot by itself rewrite the Admin Data Viewer API/UI. The
existing View Records screen must support listing these tables and rendering
columns dynamically (or its table registry/API must be updated separately).
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

TABLES = [
    "branches",
    "customers",
    "kyc_records",
    "international_customers",
    "accounts",
    "cards",
    "transactions",
    "support_tickets",
    "loan_applications",
]
EXPECTED_ROWS = {
    "branches": 60,
    "customers": 5000,
    "kyc_records": 5400,
    "international_customers": 300,
    "accounts": 8000,
    "cards": 6000,
    "transactions": 100000,
    "support_tickets": 3000,
    "loan_applications": 1500,
}
ZIP_ROOT = "B1_Smart_Data_Masking_PII/"
CSV_ROOT = ZIP_ROOT + "data/csv/"
SCHEMA_PATH = ZIP_ROOT + "sql/mysql/01_schema.sql"


def mysql_env(password: str) -> dict:
    env = os.environ.copy()
    if password:
        env["MYSQL_PWD"] = password
    return env


def mysql_command(args, extra=()):
    return [
        "mysql",
        f"--host={args.host}",
        f"--port={args.port}",
        f"--user={args.user}",
        "--default-character-set=utf8mb4",
        "--batch",
        "--raw",
        *extra,
    ]


def run_query(args, sql: str) -> str:
    # Every verification/metadata query must explicitly select the target DB.
    cp = subprocess.run(
        mysql_command(
            args,
            [f"--database={args.database}", "--skip-column-names", "-e", sql],
        ),
        text=True,
        capture_output=True,
        check=True,
        env=mysql_env(args.password),
    )
    return cp.stdout.strip()


def run_sql(args, sql: str) -> None:
    subprocess.run(
        mysql_command(args) + [args.database],
        input=sql,
        text=True,
        check=True,
        env=mysql_env(args.password),
    )


def check_mysql_tools():
    missing = [name for name in ("mysql", "mysqldump") if shutil.which(name) is None]
    if missing:
        raise RuntimeError(
            "Missing MySQL client tools on PATH: " + ", ".join(missing)
        )


def quote_identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_]+", value):
        raise RuntimeError(f"Unsafe SQL identifier: {value!r}")
    return "`" + value + "`"


def get_schema_and_columns(zf: zipfile.ZipFile):
    schema_text = zf.read(SCHEMA_PATH).decode("utf-8-sig")
    create_matches = re.findall(
        r"CREATE TABLE\s+`([^`]+)`\s*\((.*?)\)\s*ENGINE=.*?;",
        schema_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    definitions = {}
    columns = {}
    nullable = {}

    for table, body in create_matches:
        if table not in TABLES:
            continue

        # Remove FK constraints only. Keep primary keys, unique keys and indexes.
        body = re.sub(
            r",?\s*FOREIGN KEY\s*\([^)]*\)\s*REFERENCES\s*`[^`]+`\s*"
            r"\([^)]*\)(?:\s*ON DELETE\s+\w+)?(?:\s*ON UPDATE\s+\w+)?",
            "",
            body,
            flags=re.IGNORECASE,
        )
        body = re.sub(r",\s*,", ",", body)
        body = re.sub(r",\s*$", "", body.strip())

        col_names = []
        nullable_map = {}
        for line in body.splitlines():
            m = re.match(r"\s*`([^`]+)`\s+(.+?)\s*,?\s*$", line)
            if m:
                col_name, definition = m.group(1), m.group(2).rstrip(",")
                # These are column definitions, not table-level PRIMARY/UNIQUE/KEY.
                col_names.append(col_name)
                nullable_map[col_name] = not bool(
                    re.search(r"\bNOT\s+NULL\b", definition, re.IGNORECASE)
                )
        if not col_names:
            raise RuntimeError(f"Could not parse columns for {table}")
        definitions[table] = (
            f"CREATE TABLE {quote_identifier(table)} (\n{body}\n)"
            " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 "
            "COLLATE=utf8mb4_0900_ai_ci;"
        )
        columns[table] = col_names
        nullable[table] = nullable_map

    missing = [t for t in TABLES if t not in definitions]
    if missing:
        raise RuntimeError("Missing CREATE TABLE definitions: " + ", ".join(missing))
    return definitions, columns, nullable


def read_csv_metadata(zf: zipfile.ZipFile, columns):
    metadata = {}
    for table in TABLES:
        member = CSV_ROOT + table + ".csv"
        try:
            raw = zf.read(member)
        except KeyError:
            raise RuntimeError(f"CSV missing from ZIP: {member}")
        text = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="")
        reader = csv.reader(text)
        headers = next(reader, None)
        if headers != columns[table]:
            raise RuntimeError(
                f"{table}.csv headers do not match official MySQL schema.\n"
                f"CSV:    {headers}\nSchema: {columns[table]}"
            )
        count = sum(1 for _ in reader)
        if count != EXPECTED_ROWS[table]:
            raise RuntimeError(
                f"{table}.csv has {count} rows; expected {EXPECTED_ROWS[table]}"
            )
        metadata[table] = {"rows": count, "columns": headers}
    return metadata


def table_exists(args, table):
    return run_query(
        args,
        "SELECT COUNT(*) FROM information_schema.tables "
        f"WHERE table_schema='{args.database}' AND table_name='{table}'",
    ) == "1"


def external_foreign_keys(args):
    names = ",".join("'" + t + "'" for t in TABLES)
    sql = f"""
    SELECT CONCAT(TABLE_NAME, ' -> ', REFERENCED_TABLE_NAME, '.',
                  REFERENCED_COLUMN_NAME, ' [', CONSTRAINT_NAME, ']')
    FROM information_schema.KEY_COLUMN_USAGE
    WHERE CONSTRAINT_SCHEMA='{args.database}'
      AND REFERENCED_TABLE_SCHEMA='{args.database}'
      AND REFERENCED_TABLE_NAME IN ({names})
      AND TABLE_NAME NOT IN ({names})
    ORDER BY TABLE_NAME, CONSTRAINT_NAME
    """
    result = run_query(args, sql)
    return result.splitlines() if result else []


def sql_value(value: str, is_nullable: bool) -> str:
    # CSV empty cells become SQL NULL only for nullable columns.
    if value == "" and is_nullable:
        return "NULL"
    # Hex literals avoid SQL quote/backslash escaping ambiguity and preserve UTF-8.
    hex_value = value.encode("utf-8").hex()
    return f"CONVERT(X'{hex_value}' USING utf8mb4)"


def import_one_csv(args, zf, table, columns, nullable, batch_size=250):
    member = CSV_ROOT + table + ".csv"
    raw = zf.read(member)
    text = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="")
    reader = csv.DictReader(text)
    expected_columns = columns[table]
    if reader.fieldnames != expected_columns:
        raise RuntimeError(f"{table}: CSV header changed between preflight and import")

    col_sql = ", ".join(quote_identifier(c) for c in expected_columns)
    prefix = f"INSERT INTO {quote_identifier(table)} ({col_sql}) VALUES "
    batch = []

    # Keep one mysql client process per table and stream INSERT batches to stdin.
    proc = subprocess.Popen(
        mysql_command(args) + [args.database],
        stdin=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=mysql_env(args.password),
    )
    try:
        for row in reader:
            values = [
                sql_value(row.get(col, ""), nullable[table][col])
                for col in expected_columns
            ]
            batch.append("(" + ", ".join(values) + ")")
            if len(batch) >= batch_size:
                proc.stdin.write(prefix + ",\n".join(batch) + ";\n")
                batch.clear()
        if batch:
            proc.stdin.write(prefix + ",\n".join(batch) + ";\n")
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"MySQL import failed for table {table} (exit {rc})")
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        raise


def verify_import(args, metadata, columns):
    problems = []
    print("\nImported table verification:")
    for table in TABLES:
        actual_rows = int(run_query(
            args, f"SELECT COUNT(*) FROM {quote_identifier(table)}"
        ))
        actual_cols = run_query(
            args,
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            f"WHERE TABLE_SCHEMA='{args.database}' "
            f"AND TABLE_NAME='{table}' ORDER BY ORDINAL_POSITION",
        ).splitlines()
        expected_rows = metadata[table]["rows"]
        print(
            f"  {table:28} {actual_rows:>8,} rows | "
            f"{len(actual_cols):>2} columns"
        )
        if actual_rows != expected_rows:
            problems.append(
                f"{table}: got {actual_rows} rows, expected {expected_rows}"
            )
        if actual_cols != columns[table]:
            problems.append(f"{table}: imported column names/order differ from CSV")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", dest="zip_path",
                        default="B1_Smart_Data_Masking_PII_v1.0.zip")
    parser.add_argument("--host", default=os.getenv("DB_HOST", "127.0.0.1"))
    parser.add_argument("--port", default=os.getenv("DB_PORT", "3306"))
    parser.add_argument("--user", default=os.getenv("DB_USER", "root"))
    parser.add_argument("--password", default=os.getenv("DB_PASSWORD", ""))
    parser.add_argument("--database", default=os.getenv("DB_NAME", "nishjay_dev"))
    parser.add_argument("--backup-dir", default="backups")
    parser.add_argument("--execute", action="store_true",
                        help="Back up and replace the nine active banking tables")
    args = parser.parse_args()

    if args.database != "nishjay_dev":
        raise RuntimeError("This script is restricted to the approved nishjay_dev database.")
    if not args.password and not os.getenv("MYSQL_PWD"):
        raise RuntimeError(
            "Set DB_PASSWORD in PowerShell before running. "
            "The password is not saved in this file."
        )
    check_mysql_tools()

    zip_path = Path(args.zip_path).resolve()
    if not zip_path.is_file():
        raise RuntimeError(f"ZIP file not found: {zip_path}")

    with zipfile.ZipFile(zip_path) as zf:
        definitions, columns, nullable = get_schema_and_columns(zf)
        metadata = read_csv_metadata(zf, columns)

        db_exists = run_query(
            args,
            "SELECT COUNT(*) FROM information_schema.SCHEMATA "
            f"WHERE SCHEMA_NAME='{args.database}'",
        ) == "1"
        if not db_exists:
            raise RuntimeError(f"Database {args.database} does not exist.")

        # Only rename source-named tables that already exist in this app DB.
        # Other source tables are created fresh from the uploaded dataset.
        existing_tables = [t for t in TABLES if table_exists(args, t)]
        missing_tables = [t for t in TABLES if t not in existing_tables]

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        legacy = {t: f"legacy_{stamp}_{t}" for t in existing_tables}
        collisions = [n for n in legacy.values() if table_exists(args, n)]
        if collisions:
            raise RuntimeError("Legacy table-name collision: " + ", ".join(collisions))

        fks = external_foreign_keys(args)

        print(f"ZIP: {zip_path}")
        print(f"Target database: {args.database}")
        print("\nCSV validation (actual files in ZIP):")
        for table in TABLES:
            print(
                f"  {table:28} {metadata[table]['rows']:>8,} rows | "
                f"{len(metadata[table]['columns']):>2} columns"
            )
        print(f"  {'TOTAL':28} {sum(EXPECTED_ROWS.values()):>8,} rows")
        print("\nExisting external foreign keys:")
        if fks:
            for fk in fks:
                print("  " + fk)
            print(
                "\nThese references will remain attached to the OLD banking "
                "tables after they are renamed to legacy_*."
            )
        else:
            print("  None found.")

        print("\nNew tables will have source columns and primary/unique keys,")
        print("but NO foreign keys between the nine CSV tables.")
        print("\nExisting banking tables to preserve under legacy names:")
        if existing_tables:
            for table in existing_tables:
                print(f"  {table:28} -> {legacy[table]}")
        else:
            print("  None")
        print("\nNew source tables to create:")
        for table in missing_tables:
            print(f"  {table}")
        print("\nAll nine active table names will contain the uploaded source dataset.")

        if not args.execute:
            print("\nPREFLIGHT ONLY — no database changes made.")
            print("Stop the backend before execution.")
            print("After reviewing this output, run with --execute.")
            return 0

        # Full backup of the entire application database before DDL.
        backup_dir = Path(args.backup_dir).resolve()
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_file = backup_dir / f"nishjay_dev_before_saffron_{stamp}.sql"
        dump_cmd = [
            "mysqldump", f"--host={args.host}", f"--port={args.port}",
            f"--user={args.user}", "--single-transaction", "--routines",
            "--triggers", "--events", "--hex-blob",
            "--default-character-set=utf8mb4", args.database,
        ]
        print(f"\nCreating full database backup: {backup_file}")
        with backup_file.open("w", encoding="utf-8", newline="") as output:
            subprocess.run(
                dump_cmd, stdout=output, stderr=subprocess.PIPE,
                text=True, check=True, env=mysql_env(args.password),
            )
        if backup_file.stat().st_size < 1024:
            raise RuntimeError("Backup file is unexpectedly small; aborted.")

        renamed = False
        try:
            if existing_tables:
                rename_pairs = ", ".join(
                    f"{quote_identifier(t)} TO {quote_identifier(legacy[t])}"
                    for t in existing_tables
                )
                print("\nPreserving existing banking tables as legacy_* ...")
                run_sql(args, f"RENAME TABLE {rename_pairs};")
                renamed = True
            else:
                print("\nNo existing source-named banking tables need renaming.")

            print("\nCreating the nine new tables without foreign-key relationships ...")
            for table in TABLES:
                run_sql(args, definitions[table])

            print("\nImporting CSV rows:")
            for table in TABLES:
                import_one_csv(args, zf, table, columns, nullable)
                print(f"  Imported {table}: {metadata[table]['rows']:,} rows")

            problems = verify_import(args, metadata, columns)
            if problems:
                raise RuntimeError("Verification failed: " + " | ".join(problems))

            print("\nSUCCESS — all nine CSV tables imported and verified.")
            print(f"Full database backup: {backup_file}")
            print("\nOld banking tables remain preserved:")
            if existing_tables:
                for table in existing_tables:
                    print(f"  {legacy[table]}")
            else:
                print("  No pre-existing tables needed renaming.")
            print(
                "\nIMPORTANT: Update/verify the Admin Data Viewer table registry "
                "and API so View Records lists these nine tables and reads their "
                "columns dynamically. This importer does not edit React/FastAPI code."
            )
            return 0

        except Exception as exc:
            print(f"\nIMPORT FAILED: {exc}", file=sys.stderr)
            if renamed:
                print("Attempting rollback to the original table names...", file=sys.stderr)
                try:
                    # Drop partial imports, then restore only tables that existed before.
                    for table in TABLES:
                        run_sql(args, f"DROP TABLE IF EXISTS {quote_identifier(table)};")
                    pairs = ", ".join(
                        f"{quote_identifier(legacy[t])} TO {quote_identifier(t)}"
                        for t in existing_tables
                    )
                    if pairs:
                        run_sql(args, f"RENAME TABLE {pairs};")
                    print("Rollback completed; pre-existing table names restored.", file=sys.stderr)
                except Exception as rollback_error:
                    print(
                        f"ROLLBACK FAILED: {rollback_error}\n"
                        f"Do not restart the application. Backup: {backup_file}",
                        file=sys.stderr,
                    )
            print(f"Backup: {backup_file}", file=sys.stderr)
            return 5


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        print(f"MySQL command failed (exit {exc.returncode}).", file=sys.stderr)
        if exc.stderr:
            print(exc.stderr, file=sys.stderr)
        sys.exit(10)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
