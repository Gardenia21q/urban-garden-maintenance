"""Exercise a full dump, binary-log replay and attachment restore in two temporary instances."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from sqlalchemy import text

from .fixtures import fixture_engine
from .mysql_support import mysql_instance


def checked(args, *, env, stdin=None, stdout=None):
    subprocess.run(args, env=env, stdin=stdin, stdout=stdout, timeout=90, check=True)


def cli(env, program):
    return [program, "--no-defaults", "--protocol=MEMORY",
            f"--shared-memory-base-name={env['GARDEN_TEST_MYSQL_SHARED']}", "--user=root", "--default-character-set=utf8mb4"]


def client_env(env):
    return dict(env, MYSQL_PWD=env["GARDEN_DB_PASSWORD"])


def binlog_position(connection):
    row = connection.exec_driver_sql("SHOW MASTER STATUS").first()
    if row is None:
        raise RuntimeError("The temporary instance does not have binary logging enabled.")
    return str(row[0]), int(row[1])


def main():
    programs = {name: shutil.which(name) for name in ("mysql", "mysqldump", "mysqlbinlog")}
    if not all(programs.values()):
        raise RuntimeError("mysql, mysqldump and mysqlbinlog must be available on PATH.")
    with TemporaryDirectory(prefix="garden_restore_evidence_") as folder, mysql_instance() as source:
        root = Path(folder)
        checked([sys.executable, "-m", "garden_app.baseline"], env=source)
        checked([sys.executable, "-m", "alembic", "upgrade", "head"], env=source)
        with patch.dict(os.environ, source):
            origin = fixture_engine()
        try:
            with origin.begin() as connection:
                account = connection.exec_driver_sql(
                    "INSERT INTO user_account(username,password_hash) VALUES ('restore_fixture','unused_test_hash')"
                ).lastrowid
                connection.exec_driver_sql("INSERT INTO maintenance_unit(unit_name) VALUES ('full backup sample')")
            with origin.connect() as connection:
                binlog_file, beginning = binlog_position(connection)
            full = root / "full.sql"
            dump_args = cli(source, programs["mysqldump"]) + [
                "--single-transaction", "--set-gtid-purged=OFF", "--no-tablespaces", "--routines", "--triggers",
                f"--result-file={full}", "--databases", "garden_maintenance",
            ]
            checked(dump_args, env=client_env(source))
            key = "a" * 32
            sample = b"synthetic attached file for the isolated restore drill\n"
            (Path(source["GARDEN_ATTACHMENT_DIR"]) / key).write_bytes(sample)
            with origin.begin() as connection:
                case = connection.execute(text(
                    "INSERT INTO public_feedback(reporter_name,contact_info,feedback_type,location_description,"
                    "submitted_at,reporter_user_account_id) VALUES ('synthetic','synthetic','FACILITY','test',UTC_TIMESTAMP(3),:owner)"
                ), {"owner": account}).lastrowid
                connection.execute(text(
                    "INSERT INTO attachment(attachment_id,uploader_id,context_kind,media_type,created_at,public_feedback_id) "
                    "VALUES (:key,:owner,'public_feedback','image/png',UTC_TIMESTAMP(3),:case)"
                ), {"key": key, "owner": account, "case": case})
            with origin.connect() as connection:
                stop_file, ending = binlog_position(connection)
                expected = tuple(connection.execute(text(
                    "SELECT (SELECT COUNT(*) FROM maintenance_unit),(SELECT COUNT(*) FROM attachment),"
                    "(SELECT COUNT(*) FROM public_feedback)"
                )).one())
            if stop_file != binlog_file:
                raise RuntimeError("The small exercise crossed binary log files unexpectedly.")
            shutil.copyfile(Path(source["GARDEN_ATTACHMENT_DIR"]) / key, root / key)
            with origin.begin() as connection:
                connection.exec_driver_sql("INSERT INTO maintenance_unit(unit_name) VALUES ('after restore point')")
            replay = root / "replay.sql"
            with replay.open("wb") as output:
                checked([programs["mysqlbinlog"], "--no-defaults", f"--start-position={beginning}",
                         f"--stop-position={ending}", str(Path(source["GARDEN_TEST_DATADIR"]) / binlog_file)],
                        env=source, stdout=output)
        finally:
            origin.dispose()
        with mysql_instance() as destination:
            tick = perf_counter()
            args = cli(destination, programs["mysql"])
            for data in (full, replay):
                with data.open("rb") as stream:
                    checked(args, env=client_env(destination), stdin=stream)
            attachment = Path(destination["GARDEN_ATTACHMENT_DIR"]) / key
            shutil.copyfile(root / key, attachment)
            with patch.dict(os.environ, destination):
                target = fixture_engine()
            try:
                with target.connect() as connection:
                    actual = tuple(connection.execute(text(
                        "SELECT (SELECT COUNT(*) FROM maintenance_unit),(SELECT COUNT(*) FROM attachment),"
                        "(SELECT COUNT(*) FROM public_feedback)"
                    )).one())
                    saved = connection.execute(text(
                        "SELECT public_feedback_id FROM attachment WHERE attachment_id=:key"
                    ), {"key": key}).scalar_one()
            finally:
                target.dispose()
            if actual != expected or saved != case or sha256(attachment.read_bytes()).digest() != sha256(sample).digest():
                raise AssertionError("Restored row counts, reference or attachment hash differ.")
            result = {"scope": "isolated synthetic fixture", "restoreSeconds": round(perf_counter() - tick, 3),
                      "maintenanceUnits": actual[0], "attachments": actual[1], "feedbackRecords": actual[2],
                      "postCutoffWriteExcluded": True, "attachmentSha256": sha256(sample).hexdigest()}
    report = json.dumps(result, indent=2) + "\n"
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(report, encoding="utf-8")
    print(report, end="")


if __name__ == "__main__":
    main()
