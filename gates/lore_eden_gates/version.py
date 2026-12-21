#!/usr/bin/env python3
"""The installed version, as one literal.

`--require-version` is written into every package-mode lefthook block and
compared against this, so a consumer on a different pin is told rather than
silently graded by rules they did not pin. It is read from here rather than from
`importlib.metadata` because the gates also run as loose scripts out of a
checkout, where no distribution metadata exists — and a version check that
cannot answer is a version check that passes.

`gates/pyproject.toml` carries the same literal, and
`gates/tests/test_package_manifest.py` asserts the two agree.
"""

from __future__ import annotations

VERSION = "0.1.0"
