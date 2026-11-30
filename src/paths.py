"""Single source of truth for where persistent app data lives on disk -
data/, db/, cache/. Defaults to the project root (so the existing prod
setup needs zero changes/config), but overridable via the APP_DATA_ROOT
environment variable so a second, fully isolated backend process (e.g. a
dev instance behind braindev.fv.com) can point at a completely separate
data/db/cache tree without any code changes - just a different env var
when launching that process. See SETUP.md for how the dev instance is
actually started with this set.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = Path(os.environ.get("APP_DATA_ROOT", PROJECT_ROOT)).resolve()
