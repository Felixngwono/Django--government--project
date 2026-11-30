from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from django.apps import apps
from django.db.models import FileField

references = defaultdict(list)

for model in apps.get_models():
    for field in model._meta.get_fields():
        if isinstance(field, FileField):
            try:
                values = (
                    model._base_manager
                    .exclude(**{field.name: ""})
                    .values_list(field.name, flat=True)
                )
                for name in values.iterator():
                    if name:
                        references[str(name)].append(
                            f"{model._meta.label}.{field.name}"
                        )
            except Exception as exc:
                print("FIELD ERROR:", model._meta.label, field.name, exc)

def check(item):
    name, locations = item
    try:
        from django.core.files.storage import default_storage
        url = default_storage.url(name)
        request = Request(url, method="HEAD")
        with urlopen(request, timeout=30) as response:
            return name, response.status, locations, None
    except HTTPError as exc:
        return name, exc.code, locations, str(exc)
    except (URLError, Exception) as exc:
        return name, "ERROR", locations, str(exc)

items = list(references.items())
results = []

print("DATABASE:", "production govtracker")
print("UNIQUE FILE REFERENCES:", len(items))
print("TOTAL FIELD REFERENCES:", sum(map(len, references.values())))
print("Checking Cloudinary delivery...\n")

with ThreadPoolExecutor(max_workers=8) as pool:
    futures = [pool.submit(check, item) for item in items]
    for future in as_completed(futures):
        results.append(future.result())

failed = [r for r in results if r[1] != 200]
passed = len(results) - len(failed)

print("\n========== AUDIT SUMMARY ==========")
print("PASSED:", passed)
print("FAILED:", len(failed))
print("TOTAL UNIQUE:", len(results))

if failed:
    print("\n========== FILES NEEDING ATTENTION ==========")
    for name, status, locations, error in sorted(failed):
        print(f"\n{status} | {name}")
        print("REFERENCED BY:", ", ".join(locations))
        if error:
            print("DETAIL:", error)
else:
    print("\nALL DATABASE-REFERENCED FILES RETURNED HTTP 200.")
