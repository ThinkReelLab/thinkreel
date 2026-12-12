# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Task-local chat target; cached agents must use this turn's target."""
from contextvars import ContextVar

project_scope = ContextVar("project_scope", default=None)
