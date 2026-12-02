import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "FelloMarley.settings")

import django
django.setup()

from django.conf import settings
from django.db import connection
from django.core.management import call_command
from django.db.backends.base.schema import BaseDatabaseSchemaEditor


# Strict staging-only safety checks.
if settings.DATABASES["default"]["NAME"] != "govtracker_repaired":
    raise RuntimeError("SAFETY STOP: Wrong database configured")

if connection.settings_dict["NAME"] != "govtracker_repaired":
    raise RuntimeError("SAFETY STOP: Wrong active database")

connection.features.supports_foreign_keys = False

original_add_field = BaseDatabaseSchemaEditor.add_field
original_iter_column_sql = BaseDatabaseSchemaEditor._iter_column_sql


def staging_add_field(self, model, field):
    table = model._meta.db_table
    column = field.column
    was_unique = field.unique

    with self.connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = %s
              AND COLUMN_NAME = %s
            """,
            [table, column],
        )
        column_exists = cursor.fetchone()[0] > 0

    if column_exists:
        print(f"STAGING: Existing column skipped: {table}.{column}")
    else:
        if was_unique and not field.primary_key:

            def filtered_iter(
                schema_editor,
                column_db_type,
                params,
                current_model,
                current_field,
                field_db_params,
                include_default,
            ):
                for part in original_iter_column_sql(
                    schema_editor,
                    column_db_type,
                    params,
                    current_model,
                    current_field,
                    field_db_params,
                    include_default,
                ):
                    if part != "UNIQUE":
                        yield part

            BaseDatabaseSchemaEditor._iter_column_sql = filtered_iter

            try:
                original_add_field(self, model, field)
            finally:
                BaseDatabaseSchemaEditor._iter_column_sql = (
                    original_iter_column_sql
                )

            print(f"STAGING: Column added without inline UNIQUE: {table}.{column}")
        else:
            original_add_field(self, model, field)
            print(f"STAGING: Column added: {table}.{column}")

    if was_unique and not field.primary_key:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.STATISTICS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = %s
                  AND COLUMN_NAME = %s
                  AND NON_UNIQUE = 0
                """,
                [table, column],
            )
            index_exists = cursor.fetchone()[0] > 0

        if not index_exists:
            index_name = self._create_index_name(
                table, [column], suffix="_uniq"
            )
            self.execute(
                "CREATE UNIQUE INDEX %s ON %s (%s)"
                % (
                    self.quote_name(index_name),
                    self.quote_name(table),
                    self.quote_name(column),
                )
            )
            print(f"STAGING: Unique index created: {table}.{column}")
        else:
            print(f"STAGING: Unique index already exists: {table}.{column}")


BaseDatabaseSchemaEditor.add_field = staging_add_field

print("DATABASE:", connection.settings_dict["NAME"])
print("FOREIGN KEY SUPPORT:", connection.features.supports_foreign_keys)
print("STAGING COMPATIBILITY PATCH: ACTIVE")

call_command("migrate", interactive=False, verbosity=1)

print("\nSTAGING MIGRATIONS FINISHED")
