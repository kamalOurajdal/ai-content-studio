"""Record an invoice amount for a reserved external media operation."""

import argparse
from decimal import Decimal
from studio.production_media import reconcile_cost

p = argparse.ArgumentParser()
p.add_argument("cost_id")
p.add_argument("actual_usd", type=Decimal)
p.add_argument("invoice_reference")
if __name__ == "__main__":
    args = p.parse_args()
    reconcile_cost(args.cost_id, args.actual_usd, args.invoice_reference)
