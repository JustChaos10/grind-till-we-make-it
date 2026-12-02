"""Build the browser smoke test's temporary fixture from a public textile instance."""

import csv
from pathlib import Path
import subprocess
import sys

from public_data_records import verified


ARCHIVE_MD5 = "64008b541a8207b2ad04d985bfc6d7aa"
INSTANCE = "Dataset/Data_i100_f5_k10"
PLANT = "PUBLIC-TEXTILE"
STAGE = "Finishing"
OUTAGE_RESOURCE = f"{PLANT}-M1"


def read_rows(archive, filename):
    member = f"{INSTANCE}/{filename}.csv"
    contents = subprocess.run(
        ["tar.exe", "-xOf", str(archive), member],
        check=True,
        capture_output=True,
        encoding="utf-8-sig",
    ).stdout
    return list(csv.DictReader(contents.splitlines()))


def create_fixture(archive_path, database):
    from sqlalchemy import URL, create_engine
    from sqlalchemy.orm import Session

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import factory_import  # noqa: F401 - register the quality release foreign key target.
    from models import Base, Part, Resource, WorkOrder

    archive = verified(archive_path.resolve(), ARCHIVE_MD5)
    machines = read_rows(archive, "machine_capacity")
    families = read_rows(archive, "families")
    jobs = read_rows(archive, "jobs")
    if (len(jobs), len(families), len(machines)) != (100, 5, 10):
        raise ValueError("Unexpected public textile instance size.")

    parts = {
        row["family_id"]: Part(
            id=f"{PLANT}-F{row['family_id']}",
            sku_code=f"{PLANT}-F{row['family_id']}",
            name=f"Public textile family {row['family_id']}",
            segment="Textile",
            alloy_family=PLANT,
            sintering_recipe_id="unused",
            cycle_times_mins={STAGE: float(row["processing_time"])},
            requires_machining=False,
            process_route=[STAGE],
        )
        for row in families
    }
    resources = [
        Resource(
            id=f"{PLANT}-M{row['machine_id']}",
            name=f"Public textile machine {row['machine_id']}",
            plant=PLANT,
            stage=STAGE,
            alloy_compatibility=[PLANT],
        )
        for row in machines
    ]
    orders = [
        WorkOrder(
            id=f"{PLANT}-J{row['job_id']}",
            wo_number=f"{PLANT}-J{row['job_id']}",
            part_id=parts[row["family"]].id,
            plant=PLANT,
            quantity=1,
            due_date_hours=float(row["due_date"]) / 60,
            current_stage=STAGE,
        )
        for row in jobs
    ]
    # The browser runner supplies a new path inside its temporary directory.
    with database.open("xb"):
        pass
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(database)))
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session, session.begin():
            session.add_all([*parts.values(), *resources])
            session.flush()
            session.add_all(orders)
    finally:
        engine.dispose()
    return {f"{PLANT}-J{row['job_id']}" for row in jobs}
