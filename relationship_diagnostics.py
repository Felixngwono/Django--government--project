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
    print("=== PRODUCTION AUTH AND PERMISSION TABLES ===")
    with prod.cursor() as c:
        c.execute("""
            SELECT TABLE_NAME
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_TYPE = 'BASE TABLE'
              AND (
                TABLE_NAME LIKE 'auth_%'
                OR TABLE_NAME LIKE 'member_user_%'
              )
            ORDER BY TABLE_NAME
        """)
        tables = [r["TABLE_NAME"] for r in c.fetchall()]

        for table in tables:
            c.execute(f"SELECT COUNT(*) AS total FROM `{table}`")
            print(f"{table}: {c.fetchone()['total']}")

    print("\n=== USER AND GROUP PERMISSION ASSIGNMENTS ===")
    with prod.cursor() as c:
        for table in [
            "auth_group",
            "auth_group_permissions",
            "member_user_groups",
            "member_user_user_permissions",
        ]:
            if table in tables:
                c.execute(f"SELECT COUNT(*) AS total FROM `{table}`")
                print(f"{table}: {c.fetchone()['total']}")

    print("\n=== CURRENT PROJECT TYPE MODEL ===")
    try:
        model = apps.get_model("member", "ProjectType")
        print("Model:", model._meta.label)
        for field in model._meta.get_fields():
            if getattr(field, "many_to_many", False):
                print(
                    "M2M field:", field.name,
                    "| through table:", field.remote_field.through._meta.db_table
                )
    except LookupError as exc:
        print("ProjectType model not found:", exc)

    print("\n=== PROJECT TYPE MIGRATION REFERENCES ===")
    import pathlib
    migration_dir = pathlib.Path("member/migrations")
    for path in sorted(migration_dir.glob("*.py")):
        content = path.read_text(encoding="utf-8")
        if "project_Types" in content or "project_types" in content:
            print(f"\n--- {path.name} ---")
            for number, line in enumerate(content.splitlines(), 1):
                if "project_Types" in line or "project_types" in line:
                    print(f"{number}: {line.strip()}")

    print("\n=== ISSUERESPONSEPOLICY STAGING ROWS ===")
    with stage.cursor() as c:
        c.execute("""
            SELECT * FROM member_issueresponsepolicy LIMIT 10
        """)
        for row in c.fetchall():
            print(row)

finally:
    prod.close()
    stage.close()
