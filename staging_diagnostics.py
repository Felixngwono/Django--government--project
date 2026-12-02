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

def fetch(conn, sql):
    with conn.cursor() as c:
        c.execute(sql)
        return c.fetchall()

try:
    # 1. Migration records
    pm = {
        (r["app"], r["name"])
        for r in fetch(prod, "SELECT app, name FROM django_migrations")
    }
    sm = {
        (r["app"], r["name"])
        for r in fetch(stage, "SELECT app, name FROM django_migrations")
    }

    print("\n=== MIGRATION RECORD DIFFERENCES ===")
    print("Production only:", sorted(pm - sm))
    print("Staging only:", sorted(sm - pm))

    # 2. Content types: compare natural keys, not just IDs
    pc = {
        (r["app_label"], r["model"]): r["id"]
        for r in fetch(prod, """
            SELECT id, app_label, model FROM django_content_type
        """)
    }
    sc = {
        (r["app_label"], r["model"]): r["id"]
        for r in fetch(stage, """
            SELECT id, app_label, model FROM django_content_type
        """)
    }

    print("\n=== CONTENT TYPE DIFFERENCES ===")
    print("Production only:", sorted(set(pc) - set(sc)))
    print("Staging only:", sorted(set(sc) - set(pc)))
    print("Same natural key, different IDs:")
    for key in sorted(set(pc) & set(sc)):
        if pc[key] != sc[key]:
            print(key, "production ID:", pc[key], "staging ID:", sc[key])

    # 3. Permissions: compare app/model/codename
    def get_permissions(conn):
        rows = fetch(conn, """
            SELECT ct.app_label, ct.model, p.codename, p.id,
                   p.content_type_id
            FROM auth_permission p
            JOIN django_content_type ct ON ct.id = p.content_type_id
        """)
        return {
            (r["app_label"], r["model"], r["codename"]): r
            for r in rows
        }

    pp = get_permissions(prod)
    sp = get_permissions(stage)

    print("\n=== PERMISSION DIFFERENCES ===")
    print("Production only:", sorted(set(pp) - set(sp)))
    print("Staging only:", sorted(set(sp) - set(pp)))
    print("Shared permission keys:", len(set(pp) & set(sp)))

    # 4. The differently-cased many-to-many tables
    print("\n=== PROJECT TYPE JOIN TABLES ===")
    for db_name, conn in [
        ("PRODUCTION", prod),
        ("STAGING", stage),
    ]:
        print(f"\n{db_name}:")
        tables = fetch(conn, """
            SELECT TABLE_NAME
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = DATABASE()
              AND LOWER(TABLE_NAME) LIKE
                  'member_project_type_project_types'
        """)
        for row in tables:
            table = row["TABLE_NAME"]
            print("TABLE:", table)
            with conn.cursor() as c:
                c.execute(f"SHOW CREATE TABLE `{table}`")
                print(c.fetchone()["Create Table"])
                c.execute(f"SELECT COUNT(*) AS total FROM `{table}`")
                print("ROW COUNT:", c.fetchone()["total"])

finally:
    prod.close()
    stage.close()
