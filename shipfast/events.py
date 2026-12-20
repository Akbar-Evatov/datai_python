from __future__ import annotations

import datetime as dt
import json
import pathlib

import pandas as pd

from .parsing import parse_datetime

EVENT_COLUMNS = ["event_id", "shipment_id", "type", "ts"]
METRIC_COLUMNS = ["shipment_id", "delivered_at", "transit_hours", "on_time"]


def read_events(folder) -> tuple[pd.DataFrame, dict]:
    files = sorted(pathlib.Path(folder).glob("*.jsonl"), key=lambda p: p.name)
    seen_ids: set[str] = set()
    rows: list[dict] = []

    total_lines = 0
    bad_lines = 0
    duplicates = 0

    for path in files:
        with path.open(encoding="utf-8") as fh:
            for raw_line in fh:
                if raw_line.strip() == "":
                    continue
                total_lines += 1

                try:
                    obj = json.loads(raw_line)
                except json.JSONDecodeError:
                    bad_lines += 1
                    continue

                if not isinstance(obj, dict):
                    bad_lines += 1
                    continue

                if any(
                    k not in obj or obj[k] is None or (isinstance(obj[k], str) and obj[k].strip() == "")
                    for k in EVENT_COLUMNS
                ):
                    bad_lines += 1
                    continue

                try:
                    ts = parse_datetime(obj["ts"])
                except ValueError:
                    bad_lines += 1
                    continue

                if ts is None:
                    bad_lines += 1
                    continue

                event_id = str(obj["event_id"])
                if event_id in seen_ids:
                    duplicates += 1
                    continue

                seen_ids.add(event_id)
                rows.append(
                    {
                        "event_id": event_id,
                        "shipment_id": str(obj["shipment_id"]),
                        "type": str(obj["type"]),
                        "ts": ts,
                    }
                )

    events_df = pd.DataFrame(rows, columns=EVENT_COLUMNS)
    if len(events_df):
        events_df = events_df.sort_values(["ts", "event_id"]).reset_index(drop=True)

    stats = {
        "files": len(files),
        "lines": total_lines,
        "bad_lines": bad_lines,
        "duplicates": duplicates,
        "events": len(events_df),
    }
    return events_df, stats


def _to_py_datetime(val):
    if hasattr(val, "to_pydatetime"):
        return val.to_pydatetime()
    return val


def delivery_metrics(clean: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    delivered_by_sid: dict[str, list] = {}
    if len(events):
        delivered = events[events["type"] == "delivered"]
        for rec in delivered.itertuples(index=False):
            delivered_by_sid.setdefault(rec.shipment_id, []).append(_to_py_datetime(rec.ts))

    metric_rows: list[dict] = []
    ordered_clean = clean.sort_values("shipment_id") if len(clean) else clean

    for rec in ordered_clean.itertuples(index=False):
        sid = rec.shipment_id
        if rec.status == "cancelled":
            metric_rows.append(
                {"shipment_id": sid, "delivered_at": None, "transit_hours": None, "on_time": None}
            )
            continue

        created_at = _to_py_datetime(rec.created_at)
        candidates = [ts for ts in delivered_by_sid.get(sid, ()) if ts >= created_at]
        if not candidates:
            metric_rows.append(
                {"shipment_id": sid, "delivered_at": None, "transit_hours": None, "on_time": None}
            )
            continue

        delivered_at = min(candidates)
        transit_hours = round((delivered_at - created_at).total_seconds() / 3600.0, 2)
        promised = rec.promised_date
        if promised is None or pd.isna(promised):
            on_time = None
        else:
            if isinstance(promised, dt.datetime) or hasattr(promised, "date"):
                promised = promised.date()
            on_time = bool(delivered_at.date() <= promised)

        metric_rows.append(
            {
                "shipment_id": sid,
                "delivered_at": delivered_at,
                "transit_hours": transit_hours,
                "on_time": on_time,
            }
        )

    return pd.DataFrame(metric_rows, columns=METRIC_COLUMNS, dtype=object)
