"""Import the project's ``core`` package under the same module names the agents use.

The agents (``multi_agent``, ``baseline``) import ``core.schemas``, ``core.tracing`` and so on
with ``project/`` on ``sys.path``. Importing them as ``project.core.*`` instead would load a
second copy of every class, and isinstance checks between the two copies fail. So evaluation
code takes ``core`` from here, never from ``project.core``.
"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1] / "project"


def ensure_project_on_path() -> None:
    if str(PROJECT_DIR) not in sys.path:
        sys.path.insert(0, str(PROJECT_DIR))


ensure_project_on_path()

from core import schemas, tracing  # noqa: E402

__all__ = ["PROJECT_DIR", "ensure_project_on_path", "schemas", "tracing"]
