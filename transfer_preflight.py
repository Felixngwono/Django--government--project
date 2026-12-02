import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "FelloMarley.settings")

import django
django.setup()

import pymysql
from django.conf import settings
from django.apps import apps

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

def metadata(conn):
    with conn.cursor() as c:
        c.execute("""
            SELECT TABLE_NAME, COLUMN_NAME, IS_NULLABLE,
                   COLUMN_DEFAULT, EXTRA, DATA_TYPE
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
            ORDER BY TABLE_NAME, ORDINAL_POSITION
        """)
        rows = c.fetchall()

    result = {}
    for row in rows:
        result.setdefault(row["TABLE_NAME"].lower(), {
            "name": row["TABLE_NAME"],
            "columns": {}
        })
        result[row["TABLE_NAME"].lower()]["columns"][
            row["COLUMN_NAME"].lower()
        ] = row
    return result

try:
    pm = metadata(prod)
    sm = metadata(stage)

    print("=== TABLE AND COLUMN COMPATIBILITY ===")
    problems = 0

    for key, source in sorted(pm.items()):
        with prod.cursor() as c:
            c.execute(f"SELECT COUNT(*) AS n FROM `{source['name']}`")
            count = c.fetchone()["n"]

        if not count:
            continue

        target = sm.get(key)
        if not target:
            print("MISSING STAGING TABLE:", source["name"], "rows:", count)
            problems += 1
            continue

        source_cols = set(source["columns"])
        target_cols = set(target["columns"])

        missing = sorted(source_cols - target_cols)
        if missing:
            print("SOURCE COLUMNS MISSING IN STAGING:",
                  source["name"], missing)
            problems += 1

        for col in sorted(target_cols - source_cols):
            info = target["columns"][col]
            if (
                info["IS_NULLABLE"] == "NO"
                and info["COLUMN_DEFAULT"] is None
                and "auto_increment" not in info["EXTRA"].lower()
                and "generated" not in info["EXTRA"].lower()
            ):
                print("REQUIRED STAGING COLUMN HAS NO SOURCE VALUE:",
                      target["name"], info["COLUMN_NAME"])
                problems += 1

    print("\n=== PRODUCTION RELATIONSHIP AUDIT ===")
    checked = 0
    orphan_total = 0

    existing = {key: value["name"] for key, value in pm.items()}

    for model in apps.get_models(include_auto_created=True):
        source_name = existing.get(model._meta.db_table.lower())
        if not source_name:
            continue

        for field in model._meta.fields:
            if not getattr(field, "many_to_one", False):
                continue

            related = field.remote_field.model
            target_name = existing.get(related._meta.db_table.lower())
            if not target_name:
                continue

            column = field.column
            target_pk = related._meta.pk.column

            sql = f"""
                SELECT COUNT(*) AS n
                FROM `{source_name}` s
                LEFT JOIN `{target_name}` t
                  ON s.`{column}` = t.`{target_pk}`
                WHERE s.`{column}` IS NOT NULL
                  AND t.`{target_pk}` IS NULL
            """

            with prod.cursor() as c:
                c.execute(sql)
                n = c.fetchone()["n"]

            checked += 1
            if n:
                orphan_total += n
                print(
                    "ORPHAN REFERENCES:",
                    source_name, column,
                    "->", target_name, target_pk,
                    "count:", n
                )

    print("\n=== PREFLIGHT SUMMARY ===")
    print("Schema compatibility problems:", problems)
    print("Relationships checked:", checked)
    print("Orphan references:", orphan_total)

    if problems == 0 and orphan_total == 0:
        print("RESULT: PREFLIGHT PASSED")
    else:
        print("RESULT: REVIEW REQUIRED")

finally:
    prod.close()
    stage.close()
