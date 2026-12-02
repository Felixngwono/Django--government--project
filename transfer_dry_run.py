import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "FelloMarley.settings")

import django
django.setup()

import pymysql
from django.conf import settings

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
    )

prod = connect("govtracker")
stage = connect("govtracker_repaired")

def get_tables(conn):
    with conn.cursor() as c:
        c.execute("""
            SELECT TABLE_NAME
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_TYPE = 'BASE TABLE'
        """)
        return {r["TABLE_NAME"].lower(): r["TABLE_NAME"] for r in c.fetchall()}

def get_columns(conn, table):
    with conn.cursor() as c:
        c.execute("""
            SELECT COLUMN_NAME, IS_NULLABLE, COLUMN_DEFAULT, EXTRA
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = %s
            ORDER BY ORDINAL_POSITION
        """, (table,))
        return {r["COLUMN_NAME"].lower(): r for r in c.fetchall()}

def count_rows(conn, table):
    with conn.cursor() as c:
        c.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
        return c.fetchone()["n"]

def scalar(conn, sql):
    with conn.cursor() as c:
        c.execute(sql)
        return c.fetchone()["n"]

try:
    pt = get_tables(prod)
    st = get_tables(stage)

    print("=== DATABASE SAFETY ===")
    print("SOURCE: govtracker")
    print("TARGET: govtracker_repaired")
    print("Production will only be read.")
    print("No database changes will be made.")

    print("\n=== TRANSFER PLAN ===")
    total_rows = 0
    transfer_tables = 0
    skipped_tables = 0
    issues = 0

    for key, source_table in sorted(pt.items()):
        source_count = count_rows(prod, source_table)
        if source_count == 0:
            continue

        target_table = st.get(key)
        if not target_table:
            print("BLOCKED - missing target table:",
                  source_table, "rows:", source_count)
            issues += 1
            continue

        source_cols = get_columns(prod, source_table)
        target_cols = get_columns(stage, target_table)

        common = sorted(set(source_cols) & set(target_cols))
        missing = sorted(set(source_cols) - set(target_cols))
        extra = sorted(set(target_cols) - set(source_cols))

        required_extra = [
            target_cols[col]["COLUMN_NAME"]
            for col in extra
            if target_cols[col]["IS_NULLABLE"] == "NO"
            and target_cols[col]["COLUMN_DEFAULT"] is None
            and "auto_increment" not in target_cols[col]["EXTRA"].lower()
            and "generated" not in target_cols[col]["EXTRA"].lower()
        ]

        if required_extra:
            print("BLOCKED - required target columns:",
                  target_table, required_extra)
            issues += 1
            continue

        if key == "django_migrations":
            action = "SKIP - retain staging migration history"
            skipped_tables += 1
        elif key in ("django_content_type", "auth_permission"):
            action = "REPLACE staging rows, preserving production IDs"
            transfer_tables += 1
            total_rows += source_count
        elif key == "member_issueresponsepolicy":
            target_count = count_rows(stage, target_table)
            action = (
                "KEEP staging rows - verify they match production"
                if target_count else "COPY production rows"
            )
            skipped_tables += 1
        else:
            action = "COPY production rows, preserving IDs"
            transfer_tables += 1
            total_rows += source_count

        print(
            f"{source_table} -> {target_table} | "
            f"source rows={source_count} | "
            f"shared columns={len(common)} | "
            f"source-only columns={missing or 'none'} | "
            f"target-only columns={extra or 'none'} | "
            f"ACTION: {action}"
        )

    print("\n=== LEGACY COLUMN PRESERVATION CHECK ===")
    for table, column in (
        ("member_notification", "project_id"),
        ("member_project_division", "project_name"),
    ):
        if table not in pt:
            print("NOT FOUND:", table)
            continue

        with prod.cursor() as c:
            c.execute(f"""
                SELECT COUNT(*) AS total,
                       COUNT(`{column}`) AS populated
                FROM `{pt[table]}`
            """)
            result = c.fetchone()

        print(
            f"{table}.{column}: "
            f"total rows={result['total']}, "
            f"populated values={result['populated']}"
        )

    print("\n=== AUTHENTICATION / PERMISSION SAFETY ===")
    for table in (
        "django_admin_log",
        "auth_group",
        "auth_group_permissions",
        "member_user_groups",
        "member_user_user_permissions",
    ):
        if table in pt:
            print(f"Production {table}: {count_rows(prod, pt[table])} rows")

    print(
        "Production content types:",
        count_rows(prod, pt["django_content_type"])
        if "django_content_type" in pt else "MISSING"
    )
    print(
        "Staging content types:",
        count_rows(stage, st["django_content_type"])
        if "django_content_type" in st else "MISSING"
    )
    print(
        "Production permissions:",
        count_rows(prod, pt["auth_permission"])
        if "auth_permission" in pt else "MISSING"
    )
    print(
        "Staging permissions:",
        count_rows(stage, st["auth_permission"])
        if "auth_permission" in st else "MISSING"
    )

    print("\n=== SUMMARY ===")
    print("Tables planned for transfer:", transfer_tables)
    print("Tables intentionally skipped/retained:", skipped_tables)
    print("Source rows planned:", total_rows)
    print("Blocking issues:", issues)

    if issues == 0:
        print("RESULT: DRY RUN PASSED - READY FOR FINAL REVIEW")
    else:
        print("RESULT: DO NOT TRANSFER - FIX BLOCKING ISSUES")

finally:
    prod.close()
    stage.close()
