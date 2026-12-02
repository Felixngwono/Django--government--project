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

db = connect("govtracker")

try:
    with db.cursor() as c:
        checks = [
            ("member_useractivity", "metadata"),
            ("member_userpermissiongroup", "roles"),
            ("member_userpermissiongroup", "permissions"),
        ]

        print("PRODUCTION DATA VALIDATION")

        for table, column in checks:
            c.execute(f"""
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN {column} IS NULL THEN 1 ELSE 0 END) AS nulls,
                    SUM(CASE WHEN {column} IS NOT NULL
                              AND JSON_VALID({column}) = 0
                         THEN 1 ELSE 0 END) AS invalid_json
                FROM `{table}`
            """)
            print(table, column, c.fetchone())

        c.execute("""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN tender_id IS NULL THEN 1 ELSE 0 END) AS null_tender,
                   SUM(CASE WHEN tender_id IS NOT NULL THEN 1 ELSE 0 END) AS linked_tender
            FROM member_tenderapplication
        """)
        print("\nTENDER APPLICATION REFERENCES:", c.fetchone())

        c.execute("""
            SELECT COUNT(*) AS total,
                   COUNT(DISTINCT id) AS unique_ids,
                   MAX(id) AS maximum_id
            FROM member_user
        """)
        print("\nUSER ID CHECK:", c.fetchone())

finally:
    db.close()
