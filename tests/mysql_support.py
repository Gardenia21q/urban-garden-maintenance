"""Start a disposable, loopback-only MySQL instance for integration tests."""

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time


@contextmanager
def mysql_instance() -> Iterator[dict[str, str]]:
    server = shutil.which("mysqld")
    admin = shutil.which("mysqladmin")
    if not server or not admin:
        raise RuntimeError("MySQL server and mysqladmin must be on PATH.")

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    password = secrets.token_hex(24)
    shared_memory_name = "GardenTest" + secrets.token_hex(6)
    flags = subprocess.CREATE_NO_WINDOW
    with tempfile.TemporaryDirectory(prefix="garden_test_") as temporary:
        root = Path(temporary).resolve()
        if root.parent != Path(tempfile.gettempdir()).resolve():
            raise RuntimeError("Test data directory is outside the temporary directory.")
        startup = root / "startup.sql"
        startup.write_text(
            f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{password}';\n"
            f"CREATE USER 'garden_test'@'127.0.0.1' IDENTIFIED BY '{password}';\n"
            "GRANT ALL ON garden_maintenance.* TO 'garden_test'@'127.0.0.1';\n"
            "GRANT REPLICATION CLIENT ON *.* TO 'garden_test'@'127.0.0.1';\n",
            encoding="ascii",
        )
        command = [server, "--no-defaults", "--console", "--datadir=" + str(root / "data")]
        initialized = subprocess.run(
            command + ["--initialize-insecure"], capture_output=True,
            creationflags=flags, timeout=30,
        )
        if initialized.returncode:
            raise RuntimeError("Temporary MySQL initialization failed.")

        instance = subprocess.Popen(
            command + [
                "--bind-address=127.0.0.1", f"--port={port}", "--mysqlx=0",
                "--skip-name-resolve", "--log-bin-trust-function-creators=1",
                "--shared-memory", "--shared-memory-base-name=" + shared_memory_name,
                "--init-file=" + str(startup),
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
        )
        try:
            for _ in range(40):
                if instance.poll() is not None:
                    raise RuntimeError("Temporary MySQL exited before it was ready.")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        break
                except OSError:
                    time.sleep(0.2)
            else:
                raise RuntimeError("Could not reach the temporary MySQL loopback port.")

            attachments = root / "attachments"
            attachments.mkdir()
            yield dict(
                os.environ,
                GARDEN_DB_HOST="127.0.0.1", GARDEN_DB_PORT=str(port),
                GARDEN_DB_USER="garden_test", GARDEN_DB_PASSWORD=password,
                GARDEN_TEST_MYSQL="1", GARDEN_TEST_ATTACHMENT_DIR=str(attachments),
                GARDEN_ATTACHMENT_DIR=str(attachments),
                GARDEN_TEST_DATADIR=str(root / "data"),
                GARDEN_TEST_MYSQL_SHARED=shared_memory_name,
                PYTHONIOENCODING="utf-8",
            )
        finally:
            try:
                subprocess.run(
                    [admin, "--no-defaults", "--protocol=MEMORY",
                     "--shared-memory-base-name=" + shared_memory_name, "--user=root", "shutdown"],
                    env=dict(os.environ, MYSQL_PWD=password),
                    capture_output=True, timeout=6, creationflags=flags,
                )
                instance.wait(timeout=4)
            except (OSError, subprocess.TimeoutExpired):
                if instance.poll() is None:
                    instance.terminate()
                instance.wait(timeout=8)
