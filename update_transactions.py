from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional


DB_PATH = Path(__file__).with_name("models.sqlite")


def apply_cancellations(db_path: Optional[Path] = None) -> None:

    """
    identify and marking cancellation invoices (InvoiceNo starting with 'C') and their original invoices
    as returns in the operations table.
    """

    db = db_path or DB_PATH
    conn = sqlite3.connect(db)
    try:
        cur = conn.cursor()

        cur.execute("UPDATE operations SET return = 1 WHERE invoice_no LIKE 'C%'")
        cancelled = cur.rowcount

        cur.execute(
            """
            UPDATE operations
            SET return = 1
            WHERE invoice_no IN (
                SELECT substr(invoice_no, 2) FROM operations WHERE invoice_no LIKE 'C%'
            )
            """
        )
        originals = cur.rowcount

        conn.commit()
        print(f"Cancellation updates applied: cancelled={cancelled}, originals={originals}")
    finally:
        conn.close()


if __name__ == "__main__":
    apply_cancellations()
