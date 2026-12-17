# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Entry point of the frozen catena (catena-app's sidecar): the same CLI."""
import sys

from catena.__main__ import main

if __name__ == '__main__':
    sys.exit(main())
