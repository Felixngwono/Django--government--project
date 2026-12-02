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

try:
    print("=== PROJECT MODEL ===")
    model = apps.get_model("member", "Project")
    print("Model table:", model._meta.db_table)

    for field in model._meta.local_many_to_many:
        print(
            "M2M field:", field.name,
            "| through table:", field.remote_field.through._meta.db_table
        )

    print("\n=== PROJECT TYPE JOIN TABLE SCHEMAS ===")
    for label, conn, table in [
        ("PRODUCTION", prod, "member_project_type_project_types"),
        ("STAGING", stage, "member_project_type_project_Types"),
    ]:
        with conn.cursor() as c:
            c.execute(f"SHOW CREATE TABLE `{table}`")
            print(f"\n{label}:")
            print(c.fetchone()["Create Table"])

    print("\n=== ISSUE RESPONSE POLICIES ===")
    for label, conn in [("PRODUCTION", prod), ("STAGING", stage)]:
        with conn.cursor() as c:
            c.execute("""
                SELECT id, severity, target_hours, updated_by_id
                FROM member_issueresponsepolicy
                ORDER BY id
            """)
            print(label, c.fetchall())

    print("\n=== STAGING MIGRATION COUNTS ===")
    with stage.cursor() as c:
        c.execute("""
            SELECT app, COUNT(*) AS total,
                   MAX(name) AS last_migration
            FROM django_migrations
            GROUP BY app
            ORDER BY app
        """)
        for row in c.fetchall():
            print(row)

finally:
    prod.close()
    stage.close()
