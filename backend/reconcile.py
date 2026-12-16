from __future__ import annotations

import argparse
import json
import sys

from backend.database import SessionLocal, configure_database
from backend.ledger import run_reconciliation


def main() -> int:
    parser = argparse.ArgumentParser(description="AURORA BANK Double-Entry Ledger Reconciliation CLI")
    parser.add_argument("--currency", type=str, default=None, help="Filter by currency (e.g. CNY, USD)")
    parser.add_argument("--account-id", type=str, default=None, help="Filter by account ID")
    parser.add_argument("--biz-no", type=str, default=None, help="Filter by business reference number")
    parser.add_argument("--db-url", type=str, default=None, help="Optional database URL override")
    args = parser.parse_args()

    if args.db_url:
        configure_database(args.db_url)

    db = SessionLocal()
    try:
        report = run_reconciliation(
            db,
            currency=args.currency,
            account_id=args.account_id,
            biz_no=args.biz_no,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["balanced"] else 2
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
