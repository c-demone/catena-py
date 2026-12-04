# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""catena serve: the HTTP API behind catena-app, the VS Code extension and other tools."""
from .app import create_app

__all__ = ['create_app']
