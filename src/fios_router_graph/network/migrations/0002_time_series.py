"""Create the time-series collections for the unmanaged history models.

Written by hand: django-mongodb-backend creates only ordinary collections,
so this calls PyMongo's create_collection directly. The definitions are
copied here rather than imported from models.py, so later changes there
can't alter what this migration did.
"""

from django.db import migrations

RETENTION_SECONDS = 400 * 86400

# (collection, time field, meta field, granularity). The meta field names a
# series (an interface, a device); MongoDB stores each series' samples together.
TIME_SERIES = [
    ("network_trafficsample", "ts", "iface", "seconds"),
    ("network_devicesample", "ts", "mac", "minutes"),
    ("network_scan", "ts", None, "minutes"),
]


def create_collections(apps, schema_editor):
    db = schema_editor.get_database()
    for name, time_field, meta_field, granularity in TIME_SERIES:
        timeseries = {"timeField": time_field, "granularity": granularity}
        if meta_field:
            timeseries["metaField"] = meta_field
        db.create_collection(name, timeseries=timeseries, expireAfterSeconds=RETENTION_SECONDS)


def drop_collections(apps, schema_editor):
    db = schema_editor.get_database()
    for name, *_ in TIME_SERIES:
        db.drop_collection(name)


class Migration(migrations.Migration):
    dependencies = [
        ("network", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(create_collections, drop_collections),
    ]
