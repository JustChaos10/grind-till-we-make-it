# PostgreSQL upgrade and recovery check

Run from the repository root with the project virtual environment and PostgreSQL server/client binaries installed:

```powershell
.\.venv\Scripts\python.exe scripts/verify_postgres_recovery.py --pg-bin 'C:\path\to\postgresql\bin'
```

The script initializes a temporary cluster on localhost. It inserts linked synthetic records at `0001_initial`, an import batch at `0005_import_batches`, solve receipts at `0006_solve_requests`, and a lifecycle event at `0014_schedule_lifecycle`. It checks that later migrations preserve the legacy records and apply the expected defaults.

At the latest revision it adds manufacturing records, observed activity, a published plan, a replay snapshot, a continuous furnace, and a part with an approved Debinding recipe. It also adds inspection evidence, a dispatch with an execution receipt, lot-split, route-change and master-data audits, a plan decision, a production event with a measurement, an archived scheduling runtime, and an expiration event for a deleted schedule. It restores a custom-format `pg_dump` to a second database, compares all fields in the 23 application tables and the Alembic revision, and inserts a lifecycle event to check the restored ID sequence. The script stops the server and removes the temporary cluster and dump.

This checks migration and recovery mechanics, not plant-data acceptance. The records are synthetic fixtures, not historical MIM data. It does not validate every possible legacy dataset, PostgreSQL version, backup policy, access control, or production recovery time. The nullable plant field requires a real-data backfill before active orders can be scheduled; see the README.

Verified on 2026-12-01 with PostgreSQL 18.6: populated `0001_initial` upgraded through `0007_schedule_provenance`; all fields in the seven populated application tables and the revision matched after restore.

Verified on 2026-12-02 with PostgreSQL 16.16. The populated `0001_initial` database upgraded through `0011_order_queue_entry`. All fields in the eight application tables and the revision matched after restore.

Verified on 2026-12-02 with PostgreSQL 18.6. The populated `0001_initial` database upgraded through `0013_resource_utilization`. All fields in the ten application tables and the revision matched after restore.

Verified on 2026-12-02 with PostgreSQL 16.16. The populated `0001_initial` database upgraded through `0014_schedule_lifecycle`. All fields in the eleven application tables, including the lifecycle event and its retention cutoff, and the revision matched after restore. Downgrading past `0014_schedule_lifecycle` drops the lifecycle history.

Verified on 2026-12-02 with PostgreSQL 16.16. The populated `0001_initial` database upgraded through `0021_continuous_furnace`. All 13 application tables and the revision matched after restore. The next lifecycle event used the correct ID.

Verified on 2026-12-03 with PostgreSQL 16.16. The populated `0001_initial` database upgraded through `0027_debinding_recipe`. All 18 application tables and the revision matched after restore. The next lifecycle event used the correct ID.

Verified on 2026-12-25 with PostgreSQL 18.1. The populated `0001_initial` database upgraded through `0032_runtime_archives`. All 23 application tables and the revision matched after restore. The next lifecycle event used the correct ID.
