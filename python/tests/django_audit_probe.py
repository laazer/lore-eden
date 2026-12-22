#!/usr/bin/env python3
"""Exercise the audit columns in a fresh interpreter and report what happened.

Not a test module and not collected as one: it is the body of a measurement
``test_django_audit_user_model.py`` cannot take in its own process, because the
columns exist or not according to a setting read while the model classes are
built. Everything it learns is printed as one JSON object on the last line, so a
single subprocess answers every assertion on the configured side.

Run as ``python django_audit_probe.py`` with ``tests/`` on the path.
"""

from __future__ import annotations

import json
import os
import sys


def main() -> int:
    os.environ["DJANGO_SETTINGS_MODULE"] = "django_audit_settings"

    import django

    django.setup()

    from django.core import checks
    from django.core.management import call_command
    from django_app.models import AuditUserReference, Gadget, Widget

    report: dict[str, object] = {}

    report["check_errors"] = [
        str(issue) for issue in checks.run_checks() if issue.level >= checks.ERROR
    ]
    report["widget_fields"] = sorted(field.name for field in Widget._meta.concrete_fields)
    report["gadget_fields"] = sorted(field.name for field in Gadget._meta.concrete_fields)
    report["reverse_accessors"] = sorted(
        relation.get_accessor_name() for relation in AuditUserReference._meta.related_objects
    )
    report["audit_target"] = [
        Widget._meta.get_field("created_by").related_model._meta.label,
        Widget._meta.get_field("updated_by").related_model._meta.label,
    ]

    call_command("migrate", run_syncdb=True, verbosity=0)

    # Assignable and round-tripping: the column is set from a reference row, the
    # instance is re-read from the database, and the value that comes back is the
    # one that went in.
    reference = AuditUserReference.objects.create(reference_id="direct")
    widget = Widget(name="assigned", version="0.1.0")
    widget.created_by = reference
    widget.updated_by = reference
    widget.save()
    reloaded = Widget.objects.get(pk=widget.pk)
    report["round_trip"] = {
        "created_by": reloaded.created_by.reference_id,
        "updated_by": reloaded.updated_by.reference_id,
        "as_dict_keys": sorted(reloaded.as_dict()),
    }

    # `save(user=...)`: the library resolves the configured label through
    # `apps.get_model` and calls `from_user` on whatever it finds. The host's
    # method is the only thing that knows how to turn a user into a reference.
    class StubUser:
        pk = 4321

    inserted = Widget(name="audited", version="0.1.0")
    inserted.save(user=StubUser())
    # Read before the update, from its own instance: re-reading the same object
    # after the second save reports the second user for both columns, which looks
    # exactly like a `created_by` that moved.
    after_insert = Widget.objects.get(pk=inserted.pk)
    insert_authors = (
        after_insert.created_by.reference_id,
        after_insert.updated_by.reference_id,
    )

    class SecondUser:
        pk = 8765

    updating = Widget.objects.get(pk=inserted.pk)
    updating.name = "audited-again"
    updating.save(user=SecondUser())
    after_update = Widget.objects.get(pk=inserted.pk)

    report["from_user"] = {
        "created_by_after_insert": insert_authors[0],
        "updated_by_after_insert": insert_authors[1],
        "created_by_after_update": after_update.created_by.reference_id,
        "updated_by_after_update": after_update.updated_by.reference_id,
        "references_made": sorted(
            AuditUserReference.objects.values_list("reference_id", flat=True)
        ),
    }

    # A plain save, with no user, still works: the columns are nullable because
    # a system-created row has no user behind it.
    Widget(name="systemic", version="0.1.0").save()
    report["system_row_created_by_is_null"] = (
        Widget.objects.get(name="systemic").created_by_id is None
    )

    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
