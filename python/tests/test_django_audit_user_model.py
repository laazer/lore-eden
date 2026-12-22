"""The audit columns, which a library is not allowed to decide for its host.

AC2. The code this package is extracted from hard-codes its own identity app as
the foreign key target in two field declarations and resolves it a third time
inside `save()`. An abstract model in a shared library cannot name one
application's app label — so the target becomes a setting,
`LORE_EDEN_AUDIT_USER_MODEL`, and absent means *no audit columns at all* rather
than columns pointing nowhere.

Absent is the case a library has to get right. A host adopting
`lore-eden[django]` for its metadata base has no reason to own a user-reference
model, and two non-nullable-by-convention foreign keys to a model it does not
have would make the extra unusable for exactly the host it was extracted for.

The configured half runs in a fresh interpreter. Not fastidiousness: a
`CommonMetadata` subclass's columns are decided while its class body executes,
`settings.configure()` runs once per process, and Django builds each model once.
"Set" and "unset" are therefore two interpreters, and `django_audit_probe.py` is
the second one. Everything it measures comes back in one JSON object, so the
whole configured side costs one subprocess.
"""

from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
from pathlib import Path

import lore_eden
import pytest
from django.core.exceptions import ImproperlyConfigured
from django_app.models import Gadget, Widget
from lore_eden.django import audit

PACKAGE_ROOT = Path(lore_eden.__file__).resolve().parent
PYTHON_ROOT = PACKAGE_ROOT.parent
TESTS_ROOT = Path(__file__).resolve().parent
PROBE = TESTS_ROOT / "django_audit_probe.py"

#: Generous; a hang still fails rather than wedging the run.
PROBE_TIMEOUT = 120.0

#: The setting, named once. The error message a misconfigured host sees has to
#: carry it — "model not found" without the setting's name leaves them grepping.
SETTING = "LORE_EDEN_AUDIT_USER_MODEL"

#: The app label this package came out of. Named here, in a test, so the
#: assertion that no shipped module contains it can be written at all.
UPSTREAM_IDENTITY_APP = "loremaker_auth"


@functools.cache
def probe() -> dict:
    """One fresh interpreter with the audit target configured."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(TESTS_ROOT)
    env.pop("DJANGO_SETTINGS_MODULE", None)

    proc = subprocess.run(
        [sys.executable, str(PROBE)],
        capture_output=True,
        text=True,
        cwd=PYTHON_ROOT,
        env=env,
        timeout=PROBE_TIMEOUT,
        check=False,
    )

    assert proc.returncode == 0, (
        "the configured-audit probe failed:\n"
        f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


# --------------------------------------------------------------------------- #
# Unset: no columns, and everything still works
# --------------------------------------------------------------------------- #


class TestWithNoAuditModelConfigured:
    def test_the_setting_is_absent_from_this_project(self) -> None:
        """The premise of every assertion below, stated rather than assumed. A
        settings module that quietly grew the setting would make the whole class
        pass for the wrong reason."""
        from django.conf import settings

        assert not hasattr(settings, SETTING)
        assert audit.audit_user_model() is None

    @pytest.mark.parametrize("model", [Widget, Gadget], ids=["widget", "gadget"])
    def test_the_subclass_declares_no_audit_columns(self, model: type) -> None:
        """AC2. Not nullable columns, not columns pointing at a swappable
        placeholder — no columns. A nullable foreign key to a model that does not
        exist still fails `makemigrations`."""
        names = {field.name for field in model._meta.get_fields()}

        assert "created_by" not in names
        assert "updated_by" not in names

    @pytest.mark.django_db
    def test_it_still_creates_saves_and_queries(self) -> None:
        """AC2. The columns being absent is only half the claim; the other half
        is that the model works, including the `save()` override that exists to
        set the columns it does not have."""
        widget = Widget.objects.create(name="plain", version="0.1.0")

        widget.name = "renamed"
        widget.save()

        assert Widget.objects.filter(name="renamed").count() == 1
        assert Widget.objects.get(pk=widget.pk).version == "0.1.0"

    @pytest.mark.django_db
    def test_a_save_passing_a_user_is_refused_rather_than_ignored(self) -> None:
        """A host calling `save(user=...)` against an unconfigured project
        believes it is writing an audit trail. Silently dropping the argument
        gives it a row with no author and no complaint."""
        widget = Widget(name="hopeful", version="0.1.0")

        with pytest.raises(ImproperlyConfigured, match=SETTING):
            widget.save(user=object())

    @pytest.mark.django_db
    def test_the_serialised_row_has_no_audit_keys(self) -> None:
        """`as_dict()` is what a viewset returns. Keys that are always `None`
        teach a client to expect a field the project will never fill."""
        widget = Widget.objects.create(name="plain", version="0.1.0")

        body = widget.as_dict()

        assert set(body) == {"id", "name", "version", "created_at", "updated_at"}


class TestAMisconfiguredTargetIsReportedByName:
    def test_a_model_no_installed_app_provides_raises_naming_the_setting(self) -> None:
        """AC2. `apps.get_model` raises `LookupError` with no idea why anything
        was asking, so the resolution is wrapped: the message names the setting
        and the value it was given."""
        from django.test import override_settings

        with override_settings(**{SETTING: "nosuchapp.NoSuchModel"}):
            with pytest.raises(ImproperlyConfigured) as raised:
                audit.audit_user_model()

        message = str(raised.value)
        assert SETTING in message
        assert "nosuchapp.NoSuchModel" in message

    def test_a_value_that_is_not_app_label_dot_model_is_refused_too(self) -> None:
        """`apps.get_model` raises `ValueError` rather than `LookupError` for a
        string with no dot in it, which is a second exception type reaching a
        host that made one mistake."""
        from django.test import override_settings

        with override_settings(**{SETTING: "AuditUserReference"}):
            with pytest.raises(ImproperlyConfigured) as raised:
                audit.audit_user_model()

        assert SETTING in str(raised.value)

    def test_the_configured_target_resolves_when_it_does_exist(self) -> None:
        """The positive half: the wrapper is a translation of the error, not a
        refusal of every value."""
        from django.test import override_settings

        with override_settings(**{SETTING: "django_app.AuditUserReference"}):
            resolved = audit.audit_user_model()

        assert resolved is not None
        assert resolved._meta.label == "django_app.AuditUserReference"


# --------------------------------------------------------------------------- #
# Configured: the columns, and `from_user`
# --------------------------------------------------------------------------- #


class TestWithTheAuditModelConfigured:
    def test_the_app_still_passes_djangos_checks(self) -> None:
        """AC1/AC2. With the columns present there are two foreign keys per
        model and two subclasses in one app, which is where a literal
        `related_name` is reported as `fields.E304`/`E305`. The unset
        configuration cannot catch that, because it has no relations at all."""
        assert probe()["check_errors"] == []

    @pytest.mark.parametrize("key", ["widget_fields", "gadget_fields"])
    def test_both_columns_exist_on_both_subclasses(self, key: str) -> None:
        """AC2."""
        assert {"created_by", "updated_by"} <= set(probe()[key])

    def test_the_related_names_are_interpolated_per_app_and_class(self) -> None:
        """AC2/AC1. The interpolation is the reason two subclasses in one app is
        the test case: `%(app_label)s_%(class)s_created` gives four distinct
        reverse accessors, and a literal name gives a clash on the second model
        rather than on the first."""
        accessors = set(probe()["reverse_accessors"])

        assert {
            "django_app_widget_created",
            "django_app_widget_updated",
            "django_app_gadget_created",
            "django_app_gadget_updated",
        } <= accessors

    def test_the_foreign_key_points_at_the_configured_model(self) -> None:
        assert probe()["audit_target"] == [
            "django_app.AuditUserReference",
            "django_app.AuditUserReference",
        ]

    def test_the_columns_are_assignable_and_round_trip(self) -> None:
        """AC2. Written, re-read from the database, and compared — so a field
        that exists in `_meta` and never reaches a column fails here."""
        round_trip = probe()["round_trip"]

        assert round_trip["created_by"] == "direct"
        assert round_trip["updated_by"] == "direct"
        assert {"created_by", "updated_by"} <= set(round_trip["as_dict_keys"])

    def test_save_with_a_user_resolves_the_target_and_calls_from_user(self) -> None:
        """AC2. The host's `from_user` is the only thing that knows how to turn
        a user into a reference row, and the reference rows it made are the
        evidence it ran."""
        audited = probe()["from_user"]

        assert audited["created_by_after_insert"] == "4321"
        assert audited["updated_by_after_insert"] == "4321"
        assert audited["references_made"] == ["4321", "8765", "direct"]

    def test_created_by_survives_an_update_and_updated_by_does_not(self) -> None:
        """The distinction the two columns exist for. Both set on insert; only
        `updated_by` on update — a `created_by` that moves is a worse record than
        no record, because it reads as authoritative."""
        audited = probe()["from_user"]

        assert audited["created_by_after_update"] == "4321"
        assert audited["updated_by_after_update"] == "8765"

    def test_a_row_with_no_user_still_saves_with_a_null_author(self) -> None:
        """Nullable on purpose: a migration, a management command and a fixture
        all create rows no user asked for."""
        assert probe()["system_row_created_by_is_null"] is True


# --------------------------------------------------------------------------- #
# Nothing shipped names the app it came from
# --------------------------------------------------------------------------- #


class TestNoShippedModuleNamesTheUpstreamIdentityApp:
    def test_the_string_appears_in_no_file_under_the_package(self) -> None:
        """AC2. The string, not the import: the hard-coded target was a *string*
        in a field declaration and a second string inside `apps.get_model`, so an
        import-graph check would have seen nothing at all."""
        offenders = sorted(
            path.relative_to(PACKAGE_ROOT).as_posix()
            for path in PACKAGE_ROOT.rglob("*.py")
            if "__pycache__" not in path.parts
            and UPSTREAM_IDENTITY_APP in path.read_text(encoding="utf-8")
        )

        assert offenders == []

    def test_the_scan_reads_the_package_it_claims_to(self) -> None:
        """An absence assertion over an empty file list passes. The Django
        package is what this criterion is about, so its presence is the floor."""
        scanned = [path for path in PACKAGE_ROOT.rglob("*.py") if "__pycache__" not in path.parts]

        assert len(scanned) > 50
        assert (PACKAGE_ROOT / "django" / "models.py") in scanned
