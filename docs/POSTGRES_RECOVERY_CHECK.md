# PostgreSQL upgrade and recovery check

Run from the repository root with the project virtual environment and PostgreSQL server/client binaries installed:

```powershell
.\.venv\Scripts\python.exe scripts/verify_postgres_recovery.py --pg-bin 'C:\path\to\postgresql\bin'
```

The script initializes a new temporary cluster on localhost. It inserts linked synthetic legacy records at `0001_initial`, adds an import batch at `0005_import_batches` and solve receipts at `0006_solve_requests`, and checks that later migrations preserve every field. It verifies that old schedules have unknown provenance. It assigns a plant only to the fixture order with a confirmed input, leaving another order unknown, then adds a schedule with partial provenance. A custom-format `pg_dump` is restored to a second database, and every field in the seven application tables and the Alembic revision is compared. The script stops the server and removes the temporary cluster and dump. It does not connect to or change an existing database.

This checks migration and recovery mechanics, not plant-data acceptance. The records are synthetic fixtures, not historical MIM data. It does not validate every possible legacy dataset, PostgreSQL version, backup policy, access control, or production recovery time. The nullable plant field requires a real-data backfill before active orders can be scheduled; see the README.

Verified on 2026-12-01 with PostgreSQL 18.6: populated `0001_initial` upgraded through `0007_schedule_provenance`; all fields in the seven populated application tables and the revision matched after restore.
