from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import time
from typing import Iterator
import traceback

import pandas as pd
from openpyxl import load_workbook

DATASET_PATH = "onlineretail.xlsx"
RETURN_PREFIX = "C"
BATCH_SIZE = 10_000
LOG_PATH = Path(__file__).with_name("processing_append.log")
DB_PATH = Path(__file__).with_name("models.sqlite")

def log_message(message: str) -> None:
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    line = f"[{timestamp}] {message}"
    print(line, flush=True)
    with LOG_PATH.open("a", encoding="utf-8") as log_file:
        log_file.write(line + "\n")

def read_excel_in_batches(path: Path, batch_size: int = BATCH_SIZE) -> Iterator[pd.DataFrame]:
    workbook = load_workbook(path, read_only=True)
    try:
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)

        try:
            headers = next(rows)
        except StopIteration:
            return

        batch = []
        for row in rows:
            batch.append(row)
            if len(batch) == batch_size:
                yield pd.DataFrame(batch, columns=headers)
                batch = []

        if batch:
            yield pd.DataFrame(batch, columns=headers)
    finally:
        workbook.close()


def load_existing_invoices(conn: sqlite3.Connection) -> set[str]:
    try:
        existing = pd.read_sql("SELECT DISTINCT invoice_no FROM revenue_trends", conn)
        return set(existing["invoice_no"].astype(str))
    except Exception:
        return set()


def build_clean_df(path: Path = DATASET_PATH) -> pd.DataFrame:
    accessible_frames: list[pd.DataFrame] = []
    batch_counter = 0
    total_rows = 0
    start_time = time.perf_counter()
    log_message("Starting batch processing (append mode)")

    for batch in read_excel_in_batches(path, BATCH_SIZE):
        batch = batch.copy()
        batch_counter += 1
        total_rows += len(batch)

        batch["InvoiceNo"] = batch["InvoiceNo"].astype(str)
        batch["StockCode"] = batch["StockCode"].astype(str).str.strip()
        desc = batch["Description"].astype(str).str.strip().str.lower()
        batch["Description"] = desc.replace({"nan": pd.NA, "none": pd.NA, "": pd.NA})
        batch["Country"] = batch["Country"].astype(str).str.strip().str.lower()

        batch["CustomerID"] = pd.to_numeric(batch["CustomerID"], errors="coerce").astype("Int64")
        batch["Quantity"] = pd.to_numeric(batch["Quantity"], errors="coerce")
        batch["UnitPrice"] = pd.to_numeric(batch["UnitPrice"], errors="coerce")

        ts = pd.to_datetime(batch["InvoiceDate"], errors="coerce")
        batch["date"] = ts.dt.date
        batch["month"] = ts.dt.month
        batch["year"] = ts.dt.year

        batch["Sales"] = batch["Quantity"] * batch["UnitPrice"]
        batch["is_return"] = (
            batch["InvoiceNo"].str.startswith(RETURN_PREFIX) | (batch["Quantity"] < 0)
        ).astype(int)
        batch["guest"] = batch["CustomerID"].isna().astype(int)
        batch["abandoned"] = (batch["Sales"] <= 0) & (~batch["is_return"])

        accessible_frames.append(batch)
        log_message(f"Processed batch {batch_counter} | cumulative rows {total_rows}")

    accessible_df = (
        pd.concat(accessible_frames, ignore_index=True) if accessible_frames else pd.DataFrame()
    )

    duplicates = accessible_df[accessible_df.duplicated(keep=False)]
    clean_df = accessible_df.drop_duplicates()
    clean_df = clean_df[clean_df["Quantity"] > 0].copy()

    clean_df["Description"] = (
        clean_df.groupby("StockCode")["Description"].transform(lambda x: x.ffill().bfill())
    )

    elapsed = time.perf_counter() - start_time
    log_message(
        f"Done Processing DFS | ACCESSIBLE_DF shape {accessible_df.shape} | CLEAN shape {clean_df.shape} | duplicates {len(duplicates)} | elapsed {elapsed:0.2f}s"
    )
    return clean_df


#Customer revenue  trends KPI
def average_revenue_per_customer(df: pd.DataFrame) -> pd.DataFrame:
    invoice_level = df.groupby(["CustomerID", "guest", "InvoiceNo"], dropna=False).agg(
        invoice_sales=("Sales", "sum"),
        invoice_quantity=("Quantity", "sum"),
        invoice_return=("is_return", "any"),
    )

    grouped = invoice_level.groupby(["CustomerID", "guest"], dropna=False).agg(
        sales=("invoice_sales", "mean"),
        quantity=("invoice_quantity", "mean"),
        return_count=("invoice_return", "sum"),
        purchase_count=("invoice_sales", "size"),
    )

    grouped = grouped.reset_index().rename(
        columns={
            "CustomerID": "customer_id",
            "guest": "guest",
            "return_count": "return",
        }
    )
    return grouped[["customer_id", "sales", "quantity", "guest", "return", "purchase_count"]]


#country trends
def sales_per_country(df: pd.DataFrame) -> pd.DataFrame:
    grouped = df.groupby(["Country", "StockCode"], as_index=False).agg(
        sales=("Sales", "sum"),
        quantity=("Quantity", "sum"),
        return_count=("is_return", "sum"),
        order_count=("InvoiceNo", "nunique"),
    )
    grouped = grouped.rename(
        columns={
            "Country": "country",
            "StockCode": "stock_code",
            "return_count": "return",
        }
    )
    return grouped[["country", "stock_code", "sales", "quantity", "return", "order_count"]]


#Product perfomance stock code
def sales_per_stock_code(df: pd.DataFrame) -> pd.DataFrame:
    grouped = df.groupby("StockCode", as_index=False).agg(
        quantity=("Quantity", "sum"),
        sales=("Sales", "sum"),
        return_count=("is_return", "sum"),
        abandoned=("abandoned", "sum"),
    )
    grouped = grouped.rename(
        columns={"StockCode": "stock_code", "return_count": "return"}
    )
    return grouped[["stock_code", "quantity", "sales", "return", "abandoned"]]

#revenue trends
def revenue_trends(df: pd.DataFrame) -> pd.DataFrame:
    subset = df[
        [
            "InvoiceNo",
            "StockCode",
            "Quantity",
            "UnitPrice",
            "Sales",
            "date",
            "month",
            "year",
        ]
    ].rename(
        columns={
            "InvoiceNo": "invoice_no",
            "StockCode": "stock_code",
            "UnitPrice": "unit_price",
            "Quantity": "quantity",
            "Sales": "sales",
        }
    )
    return subset[
        ["invoice_no", "stock_code", "quantity", "unit_price", "sales", "date", "month", "year"]
    ]


#inventory decisions
def inventory_decisions(df: pd.DataFrame) -> pd.DataFrame:
    grouped = df.groupby(["StockCode", "Description"], as_index=False).agg(
        quantity=("Quantity", "sum"),
        sales=("Sales", "sum"),
        return_count=("is_return", "sum"),
        abandoned=("abandoned", "sum"),
    )
    grouped = grouped.rename(
        columns={
            "StockCode": "stock_code",
            "Description": "description",
            "return_count": "return",
        }
    )
    return grouped[["stock_code", "description", "quantity", "sales", "return", "abandoned"]]


#Stock tracking pricing decisions
def price_margin_decisions(df: pd.DataFrame) -> pd.DataFrame:
    grouped = df.groupby("StockCode", as_index=False).agg(
        unit_price=("UnitPrice", "mean"),
        quantity=("Quantity", "sum"),
        sales=("Sales", "sum"),
    )
    grouped = grouped.rename(columns={"StockCode": "stock_code"})
    return grouped[["stock_code", "unit_price", "quantity", "sales"]]

#operations
def operations_view(df: pd.DataFrame) -> pd.DataFrame:
    grouped = df.groupby("InvoiceNo", as_index=False).agg(
        invoice_date=("InvoiceDate", "min"),
        return_flag=("is_return", "any"),
    )
    grouped["date"] = pd.to_datetime(grouped["invoice_date"], errors="coerce").dt.date
    grouped = grouped.rename(
        columns={"InvoiceNo": "invoice_no", "return_flag": "return"}
    )
    grouped["return"] = grouped["return"].astype(int)
    return grouped[["invoice_no", "invoice_date", "return", "date"]]

#time based planning
def time_based_planning(df: pd.DataFrame) -> pd.DataFrame:
    invoice_totals = df.groupby("InvoiceNo").agg(
        purchase_amount=("Sales", "sum"),
        items_on_invoice=("Quantity", "sum"),
    )

    subset = df[
        ["date", "month", "year", "InvoiceDate", "InvoiceNo", "StockCode"]
    ].rename(
        columns={
            "InvoiceDate": "invoice_date",
            "InvoiceNo": "invoice_no",
            "StockCode": "stock_code",
        }
    )
    subset["purchase_amount"] = subset["invoice_no"].map(invoice_totals["purchase_amount"])
    subset["items_on_invoice"] = subset["invoice_no"].map(invoice_totals["items_on_invoice"])
    return subset[
        [
            "date",
            "month",
            "year",
            "invoice_date",
            "invoice_no",
            "stock_code",
            "purchase_amount",
            "items_on_invoice",
        ]
    ]

#risk management
def risk_management(df: pd.DataFrame) -> pd.DataFrame:
    grouped = df.groupby(["StockCode", "CustomerID", "guest"], dropna=False).agg(
        return_count=("is_return", "sum"),
        quantity=("Quantity", "sum"),
        sales=("Sales", "sum"),
        abandoned=("abandoned", "sum"),
    )
    grouped = grouped.reset_index().rename(
        columns={
            "StockCode": "stock_code",
            "CustomerID": "customer_id",
            "return_count": "return",
        }
    )
    return grouped[
        ["return", "quantity", "sales", "stock_code", "customer_id", "abandoned", "guest"]
    ]


def build_models(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {
        "sales_per_country": sales_per_country(df),
        "sales_per_stock_code": sales_per_stock_code(df),
        "revenue_trends": revenue_trends(df),
        "average_revenue_per_customer": average_revenue_per_customer(df),
        "inventory_decisions": inventory_decisions(df),
        "price_margin_decisions": price_margin_decisions(df),
        "operations": operations_view(df),
        "time_based_planning": time_based_planning(df),
        "risk_management": risk_management(df),
    }


def persist_models_append(models: dict[str, pd.DataFrame], conn: sqlite3.Connection, existing_invoices: set[str]) -> None:
    log_message("Appending models to SQLite (invoice de-dup on revenue_trends)")
    def merge_replace(table: str, new_frame: pd.DataFrame) -> None:
        try:
            existing = pd.read_sql(f"SELECT * FROM {table}", conn)
        except Exception:
            existing = pd.DataFrame()
        merged = pd.concat([existing, new_frame], ignore_index=True)
        merged = merged.drop_duplicates()
        # Normalize datetime/timestamp-like columns to ISO strings for SQLite compatibility.
        for col in merged.columns:
            if pd.api.types.is_datetime64_any_dtype(merged[col]):
                merged[col] = merged[col].dt.strftime("%Y-%m-%d %H:%M:%S")
            elif merged[col].dtype == object:
                if merged[col].apply(lambda x: isinstance(x, (pd.Timestamp, datetime))).any():
                    merged[col] = pd.to_datetime(merged[col], errors="coerce").dt.strftime("%Y-%m-%d %H:%M:%S")
        log_message(f"Writing merged table {table} rows {len(merged)} (new {len(new_frame)})")
        merged.to_sql(table, conn, if_exists="replace", index=False)

    try:
        # Append-only: revenue_trends filtered by new invoices
        rt = models["revenue_trends"]
        new_invoice_mask = ~rt["invoice_no"].astype(str).isin(existing_invoices)
        rt_new = rt[new_invoice_mask]
        # For safety, merge with existing to avoid duplication on reruns.
        merge_replace("revenue_trends", rt_new)
        log_message(f"Appended revenue_trends rows: {len(rt_new)} (skipped {len(rt) - len(rt_new)})")

        # For other tables, merge-and-replace to avoid duplication.
        for name, frame in models.items():
            if name == "revenue_trends":
                continue
            merge_replace(name, frame)
    except Exception as exc:
        log_message(f"Error appending models to SQLite: {exc}")
        log_message(traceback.format_exc())
        raise
    log_message("Finished append write")


if __name__ == "__main__":
    try:
        clean_df = build_clean_df(DATASET_PATH)
        models = build_models(clean_df)
        with sqlite3.connect(DB_PATH) as conn:
            existing_invoices = load_existing_invoices(conn)
            persist_models_append(models, conn, existing_invoices)
    except Exception as exc:
        log_message(f"Fatal error: {exc}")
        log_message(traceback.format_exc())
        raise
