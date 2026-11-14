# SPDX-License-Identifier: AGPL-3.0-or-later
"""What PyInstaller freezes: the same entry point as the `envidia` command."""

import sys

from envidia.cli import main

if __name__ == "__main__":
    sys.exit(main())
