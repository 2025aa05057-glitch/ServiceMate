"""Create and seed the ServiceMate database with SYNTHETIC data only.

Usage (from the project root):
    python -m database.seed            # create the DB if it is missing
    python -m database.seed --reset    # delete and recreate it

All names, phone numbers and meters below are invented.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

from config import settings
from database.db import connect, init_db

AREAS = {
    "Sector 21": "sector21,sector-21,sec 21,sec21",
    "Lakeview Colony": "lakeview,lake view",
    "Old Town": "oldtown,purana shehar",
    "Green Park": "greenpark",
    "Riverside": "river side",
}

BILL_MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10"]
FIXED_CHARGE = 150.0  # Rs per bill
RATE_PER_UNIT = 6.5   # Rs per kWh

# id, name, phone, area, meter, readings on the 5th of Jul..Oct, units billed Jul..Oct
CUSTOMERS = [
    ("CUST001", "Aarav Mehta", "9000000001", "Sector 21", "M-1001", [4100, 4410, 4705, 4985], [310, 295, 280, 270]),
    ("CUST002", "Priya Nair", "9000000002", "Lakeview Colony", "M-1002", [2200, 2390, 2570, 2745], [190, 180, 175, 168]),
    ("CUST003", "Rohan Das", "9000000003", "Old Town", "M-1003", [5000, 5180, 5350, 5510], [180, 170, 160, 155]),
    ("CUST004", "Sana Qureshi", "9000000004", "Sector 21", "M-1004", [1500, 1700, 1890, 2075], [200, 190, 185, 185]),
    ("CUST005", "Vikram Rao", "9000000005", "Green Park", "M-1005", [800, 950, 1090, 1225], [150, 140, 135, 125]),
    ("CUST006", "Meera Iyer", "9000000006", "Riverside", "M-1006", [3300, 3460, 3610, 3755], [160, 150, 145, 140]),
]

# CUST004 has already submitted a November reading (tests the one-per-month rule).
EXTRA_READINGS = [("MR-CUST004-2026-11", "CUST004", "M-1004", 2260, "2026-11-05")]

OUTAGES = [
    ("OUT-001", "Sector 21", "unplanned", "2026-11-15 09:00", "2026-11-15 18:00", "Transformer fault"),
    ("OUT-002", "Old Town", "planned", "2026-11-20 10:00", "2026-11-20 14:00", "Scheduled line maintenance"),
    ("OUT-003", "Riverside", "unplanned", "2026-11-14 22:00", "2026-11-16 12:00", "Underground cable damage"),
    ("OUT-004", "Green Park", "unplanned", "2026-11-01 08:00", "2026-11-01 11:00", "Feeder trip (resolved)"),
]

# CUST002 paid October; everyone else's October bill is unpaid.
PAID_OCTOBER = {"CUST002"}


def _next_month(ym: str) -> str:
    year, month = map(int, ym.split("-"))
    year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return f"{year:04d}-{month:02d}"


def seed(path: str | None = None) -> bool:
    """Insert the synthetic data. Returns False if the DB was already seeded."""
    init_db(path)
    now = datetime.now().isoformat(timespec="seconds")
    with connect(path) as conn:
        if conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]:
            return False
        conn.executemany("INSERT INTO service_areas VALUES (?, ?)", AREAS.items())
        for cid, name, phone, area, meter, readings, units in CUSTOMERS:
            conn.execute("INSERT INTO customers VALUES (?, ?, ?, ?, ?, 'domestic')", (cid, name, phone, area, meter))
            for i, month in enumerate(BILL_MONTHS):
                amount = round(FIXED_CHARGE + units[i] * RATE_PER_UNIT, 2)
                paid = month < "2026-10" or cid in PAID_OCTOBER
                conn.execute(
                    "INSERT INTO bills VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (f"B-{cid}-{month}", cid, month, units[i], amount, f"{_next_month(month)}-20", "paid" if paid else "unpaid"),
                )
                conn.execute(
                    "INSERT INTO meter_readings (reading_id, customer_id, meter_id, reading_value, reading_date, submitted_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (f"MR-{cid}-{month}", cid, meter, readings[i], f"{month}-05", now),
                )
        for rid, cid, meter, value, rdate in EXTRA_READINGS:
            conn.execute(
                "INSERT INTO meter_readings (reading_id, customer_id, meter_id, reading_value, reading_date, submitted_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (rid, cid, meter, value, rdate, now),
            )
        conn.executemany("INSERT INTO outages VALUES (?, ?, ?, ?, ?, ?)", OUTAGES)
    return True


def ensure_seeded(path: str | None = None) -> None:
    seed(path)


def reset_database(path: str | None = None) -> None:
    db_path = Path(path or settings.database_path)
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    seed(str(db_path))


def customer_names(path: str | None = None) -> list[str]:
    with connect(path) as conn:
        return [row[0] for row in conn.execute("SELECT customer_name FROM customers")]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="delete and recreate the database")
    options = parser.parse_args()
    if options.reset:
        reset_database()
        print(f"Database reset and seeded: {settings.database_path}")
    else:
        created = seed()
        print(f"{'Seeded' if created else 'Already seeded'}: {settings.database_path}")
