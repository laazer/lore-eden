"""The environment variable names this control plane binds a process by.

The bottom of the import graph, and that is the module's whole reason to exist:
it imports nothing from :mod:`lore_eden`, so anything may reach these two names
without taking on a package's worth of siblings. :mod:`lore_eden.environment`
needs them for Layer A's default, and so does
:mod:`lore_eden.instances.registry`, which reads them off the ambient
environment — and `registry` lives inside a package whose ``__init__`` eagerly
loads ten submodules and, through them, :mod:`lore_eden.supervision`. Taking the
names from *there* cost an importer twenty-five modules for two strings.

This file is also the **only** place in the package permitted to write either
name as a string literal. Everywhere else imports them. A second literal is a
fork, and a fork drifts: a variable renamed in the launcher and not in the
registry produces a child that registers itself twice, with no error anywhere.
The rule is enforced over every ``.py`` under ``lore_eden/`` by
``tests/test_health_import_graph.py``, exempting this file by its *filename* —
so moving this module does not quietly retire the rule.
"""

from __future__ import annotations

#: Where instance records live, overriding ``~/.lore-eden/instances``. Read by
#: :func:`lore_eden.instances.registry.default_registry_dir`.
ENV_REGISTRY_DIR = "LORE_EDEN_INSTANCES_DIR"

#: Set in a launched child's environment. A process that finds it knows the
#: launcher has already registered it, and must not register itself again.
ENV_INSTANCE_ID = "LORE_EDEN_INSTANCE_ID"
