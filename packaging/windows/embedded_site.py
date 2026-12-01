"""Use the PostgreSQL client shipped next to this embedded Python runtime."""

import os
import sys
from pathlib import Path

pg_bin = Path(sys.executable).resolve().parents[1] / "postgres" / "bin"
os.environ["PATH"] = str(pg_bin) + os.pathsep + os.environ.get("PATH", "")
os.environ["PSYCOPG_IMPL"] = "python"
