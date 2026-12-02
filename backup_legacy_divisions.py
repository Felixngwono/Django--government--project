import os
import csv
import pymysql
from django.conf import settings

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "FelloMarley.settings")

import django
django.setup()

cfg = settings.DATABASES["default"]
opts = cfg.get("OPTIONS", {})

conn = pymysql.connect(
    host=cfg["HOST"],
    port=int(cfg["PORT"]),
    user=cfg["USER"],
    password=cfg["PASSWORD"],
    database="govtracker",
    charset="utf8mb4",
    ssl=opts.get("ssl"),
    cursorclass=pymysql.cursors.DictCursor,
)

try:
    with conn.cursor() as c:
        c.execute("SELECT * FROM member_project_division ORDER BY id")
        rows = c.fetchall()

    if not rows:
        raise RuntimeError("No division records found; stopping.")

    filename = "legacy_project_division_backup.csv"
    with open(filename, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    print("BACKUP CREATED:", filename)
    print("RECORDS PRESERVED:", len(rows))
    for row in rows:
        print("ID:", row["id"], "| project_name:", row["project_name"])

finally:
    conn.close()
