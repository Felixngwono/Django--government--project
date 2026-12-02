import os
import json
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "FelloMarley.settings")

import django
django.setup()

import pymysql
from django.conf import settings

EXECUTE = "--execute" in sys.argv
BACKUP = "legacy_project_division_backup.csv"

cfg = settings.DATABASES["default"]
opts = cfg.get("OPTIONS", {})

def connect(database):
    return pymysql.connect(
        host=cfg["HOST"],
        port=int(cfg["PORT"]),
        user=cfg["USER"],
        password=cfg["PASSWORD"],
        database=database,
        charset="utf8mb4",
        ssl=opts.get("ssl"),
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
    )

prod = connect("govtracker")
stage = connect("govtracker_repaired")

def table_map(conn):
    with conn.cursor() as c:
        c.execute("""
            SELECT TABLE_NAME
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_TYPE = 'BASE TABLE'
        """)
        return {r["TABLE_NAME"].lower(): r["TABLE_NAME"] for r in c.fetchall()}

def columns(conn, table):
    with conn.cursor() as c:
        c.execute("""
            SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, COLUMN_DEFAULT, EXTRA
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = %s
            ORDER BY ORDINAL_POSITION
        """, (table,))
        return {r["COLUMN_NAME"].lower(): r for r in c.fetchall()}

def rows(conn, table):
    with conn.cursor() as c:
        c.execute(f"SELECT * FROM `{table}`")
        return c.fetchall()

def count(conn, table):
    with conn.cursor() as c:
        c.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
        return c.fetchone()["n"]

def freeze_json(value):
    if isinstance(value, dict):
        return tuple(
            (str(key), freeze_json(item))
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        )

    if isinstance(value, (list, tuple)):
        return tuple(freeze_json(item) for item in value)

    if isinstance(value, float) and value.is_integer():
        return int(value)

    return value


def normalize(value, json_value=False):
    if json_value:
        if isinstance(value, bytes):
            value = value.decode("utf-8")

        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                pass

        return freeze_json(value)

    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, float):
        return format(value, ".12g")

    return value

def transfer_value(value, table_key, column):
    # Convert SQL NULL to an empty JSON object for legacy AI sessions.
    if (
        table_key == "member_aichatsession"
        and column.lower() == "context"
        and value is None
    ):
        return "{}"

    # Convert invalid legacy zero dates to NULL.
    if isinstance(value, bytes):
        value = value.decode("utf-8")

    if isinstance(value, str) and value.startswith("0000-00-00"):
        return None

    return value

def signatures(
    data,
    source_columns,
    target_columns,
    shared_columns,
    table_key=None,
):
    result = Counter()

    for row in data:
        normalized_row = []

        for col in shared_columns:
            source_type = source_columns[col]["DATA_TYPE"].lower()
            target_type = target_columns[col]["DATA_TYPE"].lower()
            is_json = source_type == "json" or target_type == "json"

            value = row[source_columns[col]["COLUMN_NAME"]]
            value = transfer_value(value, table_key, col)

            normalized_row.append(normalize(value, json_value=is_json))

        result[tuple(normalized_row)] += 1

    return result
try:
    print("=== TRANSFER MODE ===")
    print("MODE:", "EXECUTION" if EXECUTE else "DRY RUN")
    print("SOURCE: govtracker (READ ONLY)")
    print("TARGET: govtracker_repaired")

    if not os.path.isfile(BACKUP) or os.path.getsize(BACKUP) == 0:
        raise RuntimeError("Legacy division CSV backup missing or empty.")

    pt = table_map(prod)
    st = table_map(stage)

    if len(pt) != 84 or len(st) != 84:
        raise RuntimeError(
            f"Unexpected table counts: production={len(pt)}, staging={len(st)}"
        )

    # Establish a consistent production read snapshot.
    with prod.cursor() as c:
        c.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        c.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")

    # No physical foreign keys should exist in staging.
    with stage.cursor() as c:
        c.execute("""
            SELECT COUNT(*) AS n
            FROM information_schema.TABLE_CONSTRAINTS
            WHERE CONSTRAINT_SCHEMA = DATABASE()
              AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        """)
        if c.fetchone()["n"] != 0:
            raise RuntimeError("Staging unexpectedly contains foreign keys.")

    # Ensure no staging records depend on the content type/permission IDs.
    protected_tables = (
        "django_admin_log",
        "auth_group",
        "auth_group_permissions",
        "member_user_groups",
        "member_user_user_permissions",
    )

    for name in protected_tables:
        if name in st and count(stage, st[name]) != 0:
            raise RuntimeError(
                f"Staging {name} is not empty; refusing permission replacement."
            )

    plans = []
    total_rows = 0
    skipped = []

    print("\n=== TABLE VALIDATION ===")

    for key, source_table in sorted(pt.items()):
        source_data = rows(prod, source_table)

        if not source_data:
            continue

        if key == "django_migrations":
            skipped.append((source_table, "retain staging migration history"))
            continue

        if key == "member_issueresponsepolicy":
            target_table = st.get(key)
            if not target_table:
                raise RuntimeError("Staging issue-response policy table missing.")

            source_policy = sorted(
                rows(prod, source_table),
                key=lambda row: row["id"]
            )
            target_policy = sorted(
                rows(stage, target_table),
                key=lambda row: row["id"]
            )

            def policy_signature(row):
                return (
                    row["id"],
                    row["severity"],
                    row["target_hours"],
                    row["updated_by_id"],
                )

            if sorted(map(policy_signature, source_policy)) != sorted(
                map(policy_signature, target_policy)
            ):
                print("PRODUCTION POLICIES:", source_policy)
                print("STAGING POLICIES:", target_policy)
                raise RuntimeError(
                    "Issue-response policy settings differ; refusing to continue."
                )

            print(
                "VERIFIED: all four policy settings match. "
                "Staging timestamps will be retained."
            )

            skipped.append((source_table, "existing rows verified identical"))
            continue

        target_table = st.get(key)
        if not target_table:
            raise RuntimeError(f"Missing staging table: {source_table}")

        sc = columns(prod, source_table)
        tc = columns(stage, target_table)

        source_only = set(sc) - set(tc)
        allowed_legacy = {
            "member_notification": {"project_id"},
            "member_project_division": {"project_name"},
        }.get(key, set())

        if source_only - allowed_legacy:
            raise RuntimeError(
                f"Unexpected source-only columns in {source_table}: "
                f"{sorted(source_only)}"
            )

        if key == "member_notification":
            with prod.cursor() as c:
                c.execute("""
                    SELECT COUNT(*) AS n
                    FROM member_notification
                    WHERE project_id IS NOT NULL
                """)
                if c.fetchone()["n"] != 0:
                    raise RuntimeError(
                        "Notification project_id contains data; refusing to omit it."
                    )

        shared = [col for col in sc if col in tc]

        if not shared:
            raise RuntimeError(f"No shared columns in {source_table}")

        for col in set(tc) - set(sc):
            info = tc[col]
            if (
                info["IS_NULLABLE"] == "NO"
                and info["COLUMN_DEFAULT"] is None
                and "auto_increment" not in info["EXTRA"].lower()
                and "generated" not in info["EXTRA"].lower()
            ):
                raise RuntimeError(
                    f"Required staging column has no source value: "
                    f"{target_table}.{info['COLUMN_NAME']}"
                )

        existing = count(stage, target_table)

        if existing and key not in ("auth_permission", "django_content_type"):
            raise RuntimeError(
                f"Unexpected existing staging rows: {target_table}={existing}"
            )

        plans.append({
            "key": key,
            "source": source_table,
            "target": target_table,
            "source_columns": sc,
            "target_columns": tc,
            "shared": shared,
            "data": source_data,
        })

        total_rows += len(source_data)

        print(
            f"{source_table} -> {target_table}: "
            f"{len(source_data)} rows, "
            f"{len(shared)} columns, "
            f"omitted legacy columns={sorted(source_only) or 'none'}"
        )

    print("\n=== TRANSFER SUMMARY ===")
    print("Tables to copy:", len(plans))
    print("Rows to copy:", total_rows)
    print("Tables retained:", skipped)
    print("Legacy CSV backup:", BACKUP)

    if total_rows != 1381:
        raise RuntimeError(
            f"Expected 1381 source rows based on the reviewed plan; "
            f"found {total_rows}. Recheck before transfer."
        )

    if not EXECUTE:
        print("\nDRY RUN PASSED.")
        print("No database records have been changed.")
        print("To perform the transfer, run:")
        print("python transfer_data.py --execute")
        sys.exit(0)

    print("\n=== COPYING INTO STAGING ===")

    # Content types before permissions.
    plans.sort(key=lambda p: (
        0 if p["key"] == "django_content_type"
        else 1 if p["key"] == "auth_permission"
        else 2,
        p["key"],
    ))

    try:
        # Clear only tables included in this transfer.
        for plan in plans:
            with stage.cursor() as c:
                c.execute(f"DELETE FROM `{plan['target']}`")

        for plan in plans:
            source_cols = plan["source_columns"]
            target_cols = plan["target_columns"]
            shared = plan["shared"]
            target_table = plan["target"]
            source_table = plan["source"]
            data = plan["data"]

            target_names = [target_cols[col]["COLUMN_NAME"] for col in shared]
            source_names = [source_cols[col]["COLUMN_NAME"] for col in shared]

            quoted = ", ".join(f"`{name}`" for name in target_names)
            placeholders = ", ".join(["%s"] * len(shared))

            sql = (
                f"INSERT INTO `{target_table}` ({quoted}) "
                f"VALUES ({placeholders})"
            )

            values = [
                tuple(
                    transfer_value(row[name], plan["key"], col)
                    for col, name in zip(shared, source_names)
                )
                for row in data
            ]

            with stage.cursor() as c:
                for start in range(0, len(values), 250):
                    c.executemany(sql, values[start:start + 250])

            inserted = count(stage, target_table)
            if inserted != len(data):
                raise RuntimeError(
                    f"Count mismatch in {target_table}: "
                    f"source={len(data)}, target={inserted}"
                )

            # Compare every shared source field, not just row counts.
            target_data = rows(stage, target_table)

            source_signatures = signatures(
                data,
                source_cols,
                target_cols,
                shared,
                plan["key"],
            )
            target_signatures = signatures(
                target_data,
                target_cols,
                source_cols,
                shared,
                plan["key"],
            )

            if source_signatures != target_signatures:
                raise RuntimeError(
                    f"Data verification failed for {target_table}"
                )

            print(f"VERIFIED: {target_table} ({inserted} rows)")

        stage.commit()

    except Exception:
        stage.rollback()
        raise

    print("\n=== TRANSFER COMPLETED ===")
    print("Copied rows:", total_rows)
    print("Copied tables:", len(plans))
    print("Production database was not modified.")
    print("Staging transaction committed successfully.")

finally:
    prod.rollback()
    prod.close()
    stage.close()

