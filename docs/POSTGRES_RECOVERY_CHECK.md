# PostgreSQL upgrade and recovery check

Run from the repository root with the project virtual environment and PostgreSQL server/client binaries installed:

```powershell
.\.venv\Scripts\python.exe scripts/verify_postgres_recovery.py --pg-bin 'C:\path\to\postgresql\bin'
```

The script initializes a new temporary cluster on localhost. It inserts linked synthetic records at `0001_initial`, adds an import batch at `0005_import_batches` and solve receipts at `0006_solve_requests`, and checks that later migrations preserve every field. It checks the new fields on legacy rows, then adds a plant assignment and queue timestamp, recurring calendar coverage, an archived schedule with partial provenance and a retention event, a factory-published plan, an observed queue visit, and a resource utilization window. It restores a custom-format `pg_dump` to a second database and compares all fields in the eleven application tables and the Alembic revision. The script stops the server and removes the temporary cluster and dump. It uses temporary databases only.

This checks migration and recovery mechanics, not plant-data acceptance. The records are synthetic fixtures, not historical MIM data. It does not validate every possible legacy dataset, PostgreSQL version, backup policy, access control, or production recovery time. The nullable plant field requires a real-data backfill before active orders can be scheduled; see the README.

Verified on 2026-12-01 with PostgreSQL 18.6: populated `0001_initial` upgraded through `0007_schedule_provenance`; all fields in the seven populated application tables and the revision matched after restore.

Verified on 2026-12-02 with PostgreSQL 16.16. The populated `0001_initial` database upgraded through `0011_order_queue_entry`. All fields in the eight application tables and the revision matched after restore.

Verified on 2026-12-02 with PostgreSQL 18.6. The populated `0001_initial` database upgraded through `0013_resource_utilization`. All fields in the ten application tables and the revision matched after restore.

Verified on 2026-12-02 with PostgreSQL 16.16. The populated `0001_initial` database upgraded through `0014_schedule_lifecycle`. All fields in the eleven application tables, including the lifecycle event and its retention cutoff, and the revision matched after restore. Downgrading past `0014_schedule_lifecycle` drops the lifecycle history.
