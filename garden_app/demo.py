"""Populate an empty course-demo database with synthetic identities and shared objects."""

from datetime import UTC

import click
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import text

from .access import ADMIN, CREW, FACILITY, INSTITUTION, PEST, PUBLIC, RESOURCE
from .auth import password_hash
from .database import app_database_engine

DEMO_ACCOUNTS = (
    ("demo_admin", ADMIN), ("demo_resource", RESOURCE), ("demo_crew", CREW), ("demo_pest", PEST),
    ("demo_pest_reviewer", PEST), ("demo_facility", FACILITY), ("demo_institution", INSTITUTION),
    ("demo_public", PUBLIC),
)


@click.command("seed-demo")
@click.password_option(help="Password for the synthetic demonstration accounts.")
@with_appcontext
def seed_demo(password):
    """Initialize an empty demonstration database with synthetic data."""
    district = current_app.config["GARDEN_DISTRICT_NAME"]
    if not district or len(district) > 64:
        raise click.ClickException("Set GARDEN_DISTRICT_NAME before seeding.")
    if not 1 <= len(password) <= 1024:
        raise click.ClickException("Password must have 1 to 1024 characters.")
    now = current_app.extensions["clock"]().astimezone(UTC).replace(tzinfo=None)
    hashes = {name: password_hash(password) for name, _ in DEMO_ACCOUNTS}
    with app_database_engine().begin() as connection:
        connection.execute(text("SELECT role_id FROM role WHERE role_name=:role FOR UPDATE"), {"role": ADMIN}).first()
        if connection.exec_driver_sql(
            "SELECT EXISTS(SELECT 1 FROM user_account) OR EXISTS(SELECT 1 FROM green_space)"
        ).scalar_one():
            raise click.ClickException("Demo seed requires an empty application database.")
        unit = connection.exec_driver_sql("INSERT INTO maintenance_unit(unit_name) VALUES ('演示养护单位')").lastrowid
        team = connection.exec_driver_sql("INSERT INTO maintenance_team(team_name) VALUES ('演示养护班组')").lastrowid
        for username, role in DEMO_ACCOUNTS:
            identifier = connection.execute(text(
                "INSERT INTO user_account(username,password_hash,maintenance_team_id) VALUES (:name,:hash,:team)"
            ), {"name": username, "hash": hashes[username], "team": team if role == CREW else None}).lastrowid
            result = connection.execute(text(
                "INSERT INTO user_role(user_account_id,role_id) SELECT :owner,role_id FROM role WHERE role_name=:role"
            ), {"owner": identifier, "role": role})
            if result.rowcount != 1:
                raise click.ClickException("Role dictionary is incomplete.")
        green = connection.execute(text(
            "INSERT INTO green_space(name,space_type,area_m2,district_name,maintenance_grade,"
            "center_longitude,center_latitude,established_year,maintenance_unit_id) "
            "VALUES ('演示公园','PARK',1000,:district,'FIRST',116.100000,40.100000,:year,:unit)"
        ), {"district": district, "unit": unit, "year": now.year}).lastrowid
        facility = connection.execute(text(
            "INSERT INTO irrigation_facility(green_space_id,facility_type,coverage_area_m2,commissioned_at) "
            "VALUES (:green,'DRIP',100,:when)"
        ), {"green": green, "when": now}).lastrowid
        connection.exec_driver_sql("INSERT INTO plant_species(species_name) VALUES ('演示植物')")
        connection.exec_driver_sql(
            "INSERT INTO pest_species(chinese_name,occurrence_pattern,danger_grade) VALUES ('演示分类','合成数据','LIGHT')"
        )
        connection.exec_driver_sql("INSERT INTO material(material_name,stock_unit) VALUES ('演示耗材','kg')")
        connection.exec_driver_sql("INSERT INTO pesticide(pesticide_name,stock_unit) VALUES ('演示库存项','L')")
        connection.execute(text(
            "INSERT INTO adoption_target(target_type,target_id,green_space_id) VALUES ('GREEN_SPACE',:id,:id)"
        ), {"id": green})
    click.echo(f"Demo created. Green space {green}, facility {facility}, team {team}.")
    click.echo("Accounts: " + ", ".join(name for name, _ in DEMO_ACCOUNTS))
