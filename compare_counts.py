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

try:
    def get_counts(conn):
        counts = {}
        with conn.cursor() as c:
            c.execute("""
                SELECT TABLE_NAME
                FROM information_schema.TABLES
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_TYPE = 'BASE TABLE'
                ORDER BY TABLE_NAME
            """)
            tables = [r["TABLE_NAME"] for r in c.fetchall()]

            for table in tables:
                c.execute(f"SELECT COUNT(*) AS total FROM `{table}`")
                counts[table] = c.fetchone()["total"]

        return counts

    production = get_counts(prod)
    staging = get_counts(stage)

    print("PRODUCTION TABLES:", len(production))
    print("STAGING TABLES:", len(staging))

    print("\nNON-EMPTY PRODUCTION TABLES:")
    for table, count in production.items():
        if count:
            print(f"{table}: {count}")

    print("\nNON-EMPTY STAGING TABLES:")
    for table, count in staging.items():
        if count:
            print(f"{table}: {count}")

    print("\nTABLES PRESENT IN ONLY ONE DATABASE:")
    print("Production only:", sorted(set(production) - set(staging)))
    print("Staging only:", sorted(set(staging) - set(production)))

    print("\nCOUNT DIFFERENCES:")
    for table in sorted(set(production) & set(staging)):
        if production[table] != staging[table]:
            print(
                f"{table}: production={production[table]}, "
                f"staging={staging[table]}"
            )

    print("\nCOUNT COMPARISON COMPLETE")

finally:
    prod.close()
    stage.close()
