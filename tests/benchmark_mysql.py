"""Compare equivalent queries on reproducible synthetic records in temporary MySQL."""

from datetime import datetime, timedelta
from json import dumps, loads
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch

from sqlalchemy import text

from .fixtures import fixture_engine
from .mysql_support import mysql_instance

BASE = datetime(2025, 1, 1)
ROWS = 18000
REPEATS = 7


def populate(connection):
    unit = connection.exec_driver_sql("INSERT INTO maintenance_unit(unit_name) VALUES ('Synthetic unit')").lastrowid
    green = connection.execute(text(
        "INSERT INTO green_space(name,space_type,area_m2,district_name,maintenance_grade,center_longitude,"
        "center_latitude,established_year,maintenance_unit_id) VALUES ('Synthetic green','PARK',100,'Test','FIRST',0,0,2024,:unit)"
    ), {"unit": unit}).lastrowid
    account = connection.exec_driver_sql(
        "INSERT INTO user_account(username,password_hash) VALUES ('benchmark_only','not-used')"
    ).lastrowid
    facility = connection.execute(text(
        "INSERT INTO irrigation_facility(green_space_id,facility_type,coverage_area_m2,commissioned_at) "
        "VALUES (:green,'DRIP',100,'2024-01-01')"
    ), {"green": green}).lastrowid
    plant = connection.exec_driver_sql("INSERT INTO plant_species(species_name) VALUES ('Synthetic plant')").lastrowid
    pest = connection.exec_driver_sql(
        "INSERT INTO pest_species(chinese_name,occurrence_pattern,danger_grade) VALUES ('Synthetic category','Test','LIGHT')"
    ).lastrowid
    for offset in range(0, ROWS, 1000):
        batch = [{"at": BASE + timedelta(hours=index), "actor": account, "facility": facility,
                  "green": green, "plant": plant, "pest": pest, "amount": index % 9}
                 for index in range(offset, min(offset + 1000, ROWS))]
        connection.execute(text(
            "INSERT INTO irrigation_log(irrigation_facility_id,started_at,ended_at,irrigation_method,"
            "water_volume_m3,water_source_type,operator_user_account_id) "
            "VALUES (:facility,:at,:at,'TEST',:amount,'RECLAIMED',:actor)"
        ), batch)
        connection.execute(text(
            "INSERT INTO pest_monitoring(green_space_id,plant_species_id,pest_species_id,affected_plant_count,"
            "severity,observed_at,observer_user_account_id,review_status) "
            "VALUES (:green,:plant,:pest,:amount,'LIGHT',:at,:actor,'APPROVED')"
        ), batch)


def compare(connection, table, time_field, measure, predicate=""):
    start, end = datetime(2026, 2, 28, 16), datetime(2026, 3, 31, 16)
    params = {"start": start, "end": end, "month": "2026-03"}
    select = f"SELECT COUNT(*),SUM({measure}) FROM {table} WHERE {predicate}"
    baseline = text(select + f"DATE_FORMAT(DATE_ADD({time_field},INTERVAL 8 HOUR),'%Y-%m')=:month")
    candidate = text(select + f"{time_field}>=:start AND {time_field}<:end")
    expected = connection.execute(baseline, params).one()
    if connection.execute(candidate, params).one() != expected:
        raise AssertionError(f"Different query results for {table}")
    index = f"idx_bench_{table}_time"
    connection.exec_driver_sql(f"CREATE INDEX {index} ON {table} ({time_field})")
    try:
        result = {}
        timings = {"expression": [], "range": []}
        variants = (("expression", baseline), ("range", candidate))
        for label, query in variants:
            connection.execute(query, params).one()
            plan = connection.execute(text("EXPLAIN FORMAT=JSON " + query.text), params).scalar_one()
            result[label] = {"plan": loads(plan)}
        for repeat in range(REPEATS):
            for label, query in variants[::(-1 if repeat % 2 else 1)]:
                tick = perf_counter()
                if connection.execute(query, params).one() != expected:
                    raise AssertionError(f"Different timed results for {table}")
                timings[label].append((perf_counter() - tick) * 1000)
        for label, times in timings.items():
            result[label]["medianMs"] = round(median(times), 3)
        return result | {"result": [str(value) for value in expected]}
    finally:
        connection.exec_driver_sql(f"DROP INDEX {index} ON {table}")


def main():
    with mysql_instance() as env:
        for args in (["garden_app.baseline"], ["alembic", "upgrade", "head"]):
            subprocess.run([sys.executable, "-m", *args], env=env, check=True, stdout=sys.stderr)
        with patch.dict(os.environ, env):
            engine = fixture_engine()
            try:
                with engine.begin() as connection:
                    populate(connection)
                with engine.connect() as connection:
                    result = {
                        "mysql": connection.exec_driver_sql("SELECT VERSION()").scalar_one(),
                        "rowsPerTable": ROWS,
                        "samplesPerVariant": REPEATS,
                        "waterUse": compare(connection, "irrigation_log", "started_at", "water_volume_m3"),
                        "pestOccurrences": compare(connection, "pest_monitoring", "observed_at",
                                                   "affected_plant_count", "review_status='APPROVED' AND "),
                    }
            finally:
                engine.dispose()
    evidence = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    report = dumps(result, ensure_ascii=False, indent=2)
    if evidence is None:
        print(report)
    else:
        evidence.write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
