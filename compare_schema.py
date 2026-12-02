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
        charset=opts.get("charset", "utf8mb4"),
        ssl=opts.get("ssl"),
        cursorclass=pymysql.cursors.DictCursor,
    )

def get_schema(conn):
    result = {}
    with conn.cursor() as c:
        c.execute("""
            SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE,
                   IS_NULLABLE, COLUMN_DEFAULT, EXTRA,
                   CHARACTER_SET_NAME, COLLATION_NAME
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
            ORDER BY TABLE_NAME, ORDINAL_POSITION
        """)
        for r in c.fetchall():
            result.setdefault(r["TABLE_NAME"], {})[r["COLUMN_NAME"]] = (
                r["COLUMN_TYPE"], r["IS_NULLABLE"],
                str(r["COLUMN_DEFAULT"]), r["EXTRA"],
                r["CHARACTER_SET_NAME"], r["COLLATION_NAME"]
            )
    return result

production = connect("govtracker")
staging = connect("govtracker_repaired")

try:
    prod = get_schema(production)
    stage = get_schema(staging)

    print("PRODUCTION TABLES:", len(prod))
    print("STAGING TABLES:", len(stage))
    print("MISSING TABLES:", sorted(set(prod) - set(stage)))
    print("EXTRA TABLES:", sorted(set(stage) - set(prod)))

    differences = 0

    for table in sorted(set(prod) & set(stage)):
        missing = set(prod[table]) - set(stage[table])
        extra = set(stage[table]) - set(prod[table])
        changed = {
            col for col in set(prod[table]) & set(stage[table])
            if prod[table][col] != stage[table][col]
        }

        if missing or extra or changed:
            differences += 1
            print("\nTABLE:", table)
            if missing:
                print("MISSING COLUMNS:", sorted(missing))
            if extra:
                print("EXTRA COLUMNS:", sorted(extra))
            for col in sorted(changed):
                print("DIFFERENT:", col)
                print("  PRODUCTION:", prod[table][col])
                print("  STAGING:   ", stage[table][col])

    print("\nTABLES WITH COLUMN DIFFERENCES:", differences)
    print("COMPARISON COMPLETE")

finally:
    production.close()
    staging.close()
