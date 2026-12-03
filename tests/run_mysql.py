"""Run an integration suite on an isolated server using only synthetic data."""

import subprocess
import sys

from .mysql_support import mysql_instance


def main() -> int:
    with mysql_instance() as env:
        baseline = subprocess.run(
            [sys.executable, "-m", "garden_app.baseline"], env=env, check=False
        )
        if baseline.returncode:
            return baseline.returncode
        migration = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=False
        )
        if migration.returncode:
            return migration.returncode
        return subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            env=env,
            check=False,
        ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
