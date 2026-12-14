# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

"""Pytest plugin that selects the owner database role, which creates the test database.

Loaded with ``-p`` so it runs before pytest-django loads the settings.
"""

import os

os.environ.setdefault("OSDS_DATABASE_ROLE", "owner")
