import os
import hashlib
from pathlib import Path
from collections import defaultdict

os.environ["DB_NAME"] = "django-government"
os.environ["DB_USER"] = "root"
os.environ["DB_PASSWORD"] = ""
os.environ["DB_HOST"] = "127.0.0.1"
os.environ["DB_PORT"] = "3306"

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "FelloMarley.settings")

import django
django.setup()

from django.conf import settings
from django.apps import apps
from django.db import connection
from django.db.models import FileField

connection.settings_dict["OPTIONS"].pop("ssl", None)

media_root = Path(settings.MEDIA_ROOT)

hash_groups = defaultdict(list)

print("\nSCANNING MEDIA FILES...\n")

for path in media_root.rglob("*"):
    if path.is_file():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        relative_path = path.relative_to(media_root).as_posix()
        hash_groups[digest].append((relative_path, path.stat().st_size))

duplicates = {
    digest: files
    for digest, files in hash_groups.items()
    if len(files) > 1
}

all_paths = {
    relative_path
    for files in duplicates.values()
    for relative_path, size in files
}

references = defaultdict(list)

print("CHECKING ALL DJANGO FILE FIELDS...\n")

for model in apps.get_models():
    for field in model._meta.fields:
        if isinstance(field, FileField):
            records = model.objects.filter(
                **{field.name + "__in": list(all_paths)}
            ).values_list("pk", field.name)

            for pk, filename in records:
                references[filename].append(
                    f"{model.__name__} ID={pk} ({field.name})"
                )

potential_savings = 0

for number, (digest, files) in enumerate(duplicates.items(), 1):
    print(f"\nDUPLICATE GROUP {number}")
    print(f"SHA256: {digest}")

    for filename, size in files:
        refs = references.get(filename, [])
        status = "REFERENCED - KEEP" if refs else "NO DB REFERENCE FOUND"

        print(f"  {filename} ({size / 1024 / 1024:.2f} MB)")
        print(f"    {status}")

        for ref in refs:
            print(f"    -> {ref}")

    referenced_files = [
        filename for filename, size in files
        if references.get(filename)
    ]

    if referenced_files:
        keep = set(referenced_files)
        for filename, size in files:
            if filename not in keep:
                potential_savings += size
    else:
        potential_savings += sum(size for filename, size in files)

print("\nINSPECTION COMPLETE")
print(
    "Potential savings if unreferenced copies are safely removed: "
    f"{potential_savings / 1024 / 1024:.2f} MB"
)
