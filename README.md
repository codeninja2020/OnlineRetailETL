# Data Processing Pipeline

## One-time setup
1. Activate firtual environment :
   ```bash
   #python3 -m venv venv
   source venv/bin/activate
   #pip install -r requirements.txt
   ```
2. Place the initial dataset `onlineretail.xlsx` in this `final/` directory (already present).

## Initial load
Run the full rebuild to create/refresh all tables in `models.sqlite`:
```bash
python3 datamodels.py
```

## Continuous loading
Use the scheduler to pick up new `.xlsx` files dropped into this `final/` directory:
```bash
SCHEDULE_INTERVAL_MINUTES=10 python3 scheduler.py
```
- Adjust `SCHEDULE_INTERVAL_MINUTES` to change the polling interval (minimum 1 minute).
- New files should be placed directly in `final/` (temp `~$*` files and the baseline `onlineretail.xlsx` are skipped).
- Processed files are moved to `final/processed/` with a timestamped name.

## Notes
- Returns are identified by `InvoiceNo` starting with `C` or negative quantity; cancellation updates mark both the `C...` invoice and the original as returned in `operations`.
- Aggregates and flags (sales, returns, guests, abandoned) are materialized into `models.sqlite` for analysis and queries.
