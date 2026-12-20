from __future__ import annotations

import argparse
import csv
import json
import pathlib
import sys

import pandas as pd

from .api import ApiClient
from .cleaning import CLEAN_COLUMNS, clean_shipments, load_reference, read_shipments
from .events import delivery_metrics, read_events
from .load import load_shipments
from .report import REPORT_COLUMNS, carrier_report


def _fmt_dt(val) -> str:
    if val is None or pd.isna(val):
        return ""
    if hasattr(val, "to_pydatetime"):
        val = val.to_pydatetime()
    return val.strftime("%Y-%m-%d %H:%M:%S")


def _fmt_date(val) -> str:
    if val is None or pd.isna(val):
        return ""
    return val.strftime("%Y-%m-%d")


def _fmt_float(val, decimals: int) -> str:
    if val is None or pd.isna(val):
        return ""
    return f"{float(val):.{decimals}f}"


def _fmt_bool(val) -> str:
    if val is None or pd.isna(val):
        return ""
    return "true" if bool(val) else "false"


def _write_clean_csv(df: pd.DataFrame, path: pathlib.Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(CLEAN_COLUMNS)
        for rec in df.itertuples(index=False):
            writer.writerow(
                [
                    rec.shipment_id,
                    "" if rec.customer_phone is None or pd.isna(rec.customer_phone) else rec.customer_phone,
                    rec.carrier_code,
                    rec.origin_city,
                    rec.dest_city,
                    _fmt_dt(rec.created_at),
                    _fmt_date(rec.promised_date),
                    _fmt_float(rec.weight_kg, 3),
                    _fmt_float(rec.cost, 2),
                    rec.currency,
                    rec.status,
                    _fmt_dt(rec.updated_at),
                ]
            )


def _write_metrics_csv(df: pd.DataFrame, path: pathlib.Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["shipment_id", "delivered_at", "transit_hours", "on_time"])
        for rec in df.itertuples(index=False):
            writer.writerow(
                [
                    rec.shipment_id,
                    _fmt_dt(rec.delivered_at),
                    _fmt_float(rec.transit_hours, 2),
                    _fmt_bool(rec.on_time),
                ]
            )


def _write_report_csv(df: pd.DataFrame, path: pathlib.Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(REPORT_COLUMNS)
        for rec in df.itertuples(index=False):
            writer.writerow(
                [
                    rec.carrier_code,
                    rec.carrier_name,
                    rec.shipments,
                    rec.delivered,
                    _fmt_float(rec.on_time_rate, 4),
                    _fmt_float(rec.avg_transit_hours, 2),
                    _fmt_float(rec.revenue_usd, 2),
                ]
            )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--api-url", required=True)
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--dsn")
    a = ap.parse_args(argv)

    data_dir = pathlib.Path(a.data)
    out_dir = pathlib.Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    carriers, cities = load_reference(data_dir)
    raw = read_shipments(data_dir / "shipments.csv")
    clean, rejects = clean_shipments(raw, carriers, cities)

    events_df, event_stats = read_events(data_dir / "events")
    metrics = delivery_metrics(clean, events_df)

    client = ApiClient(a.api_url, a.api_key)
    report = carrier_report(clean, metrics, carriers, client.get_rate)
    customers = client.get_all_customers()

    if a.dsn:
        load_shipments(clean, a.dsn)

    _write_clean_csv(clean, out_dir / "clean_shipments.csv")
    rejects.to_csv(out_dir / "rejects.csv", index=False)
    _write_metrics_csv(metrics, out_dir / "delivery_metrics.csv")
    _write_report_csv(report, out_dir / "carrier_report.csv")

    rejects_by_reason = (
        {str(k): int(v) for k, v in rejects["reason"].value_counts().sort_index().items()}
        if len(rejects)
        else {}
    )
    summary = {
        "rows_read": int(len(raw)),
        "clean": int(len(clean)),
        "rejected": int(len(rejects)),
        "rejects_by_reason": rejects_by_reason,
        "events": event_stats,
        "customers": int(len(customers)),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
