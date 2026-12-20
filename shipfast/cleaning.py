from __future__ import annotations

import json
import pathlib

import pandas as pd

from .parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight

CLEAN_COLUMNS = [
    "shipment_id",
    "customer_phone",
    "carrier_code",
    "origin_city",
    "dest_city",
    "created_at",
    "promised_date",
    "weight_kg",
    "cost",
    "currency",
    "status",
    "updated_at",
]

VALID_STATUSES = {"created", "in_transit", "delivered", "cancelled", "lost"}


def load_reference(data_dir) -> tuple[list[dict], dict]:
    d = pathlib.Path(data_dir)
    carriers = json.loads((d / "carriers.json").read_text(encoding="utf-8"))["carriers"]
    cities = json.loads((d / "cities.json").read_text(encoding="utf-8"))
    return carriers, cities


def read_shipments(path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")


def _build_city_lookup(cities: dict) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for canonical, aliases in cities.items():
        lookup[canonical.strip().casefold()] = canonical
        for alias in aliases:
            lookup[str(alias).strip().casefold()] = canonical
    return lookup


def _normalize_status(value: str) -> str:
    s = value.strip().lower().replace("-", "_").replace(" ", "_")
    if s == "canceled":
        return "cancelled"
    return s


def clean_shipments(raw: pd.DataFrame, carriers: list[dict], cities: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    valid_carriers = {c["code"].strip().upper() for c in carriers}
    city_lookup = _build_city_lookup(cities)

    rejects_rows: list[dict] = []
    latest: dict[str, tuple] = {}

    for row_num, rec in enumerate(raw.itertuples(index=False), start=1):
        sid = str(rec.shipment_id).strip()
        if sid == "":
            rejects_rows.append({"row": row_num, "shipment_id": "", "reason": "MISSING_ID"})
            continue

        updated_at = parse_datetime(rec.updated_at)
        prev = latest.get(sid)
        if prev is None or (updated_at, row_num) > (prev[0], prev[1]):
            latest[sid] = (updated_at, row_num, rec)

    clean_rows: list[dict] = []

    for sid, (updated_at, row_num, rec) in latest.items():
        try:
            created_at = parse_datetime(rec.created_at)
            promised_date = parse_date(rec.promised_date)
        except ValueError:
            rejects_rows.append({"row": row_num, "shipment_id": sid, "reason": "BAD_DATE"})
            continue
        if created_at is None:
            rejects_rows.append({"row": row_num, "shipment_id": sid, "reason": "BAD_DATE"})
            continue

        try:
            weight_kg = parse_weight(rec.weight_kg)
        except ValueError:
            rejects_rows.append({"row": row_num, "shipment_id": sid, "reason": "BAD_WEIGHT"})
            continue
        if weight_kg is None or weight_kg <= 0:
            rejects_rows.append({"row": row_num, "shipment_id": sid, "reason": "BAD_WEIGHT"})
            continue

        try:
            cost = parse_amount(rec.cost)
        except ValueError:
            rejects_rows.append({"row": row_num, "shipment_id": sid, "reason": "BAD_COST"})
            continue
        if cost is None or cost <= 0:
            rejects_rows.append({"row": row_num, "shipment_id": sid, "reason": "BAD_COST"})
            continue

        carrier_code = str(rec.carrier_code).strip().upper()
        if carrier_code not in valid_carriers:
            rejects_rows.append({"row": row_num, "shipment_id": sid, "reason": "UNKNOWN_CARRIER"})
            continue

        origin_city = city_lookup.get(str(rec.origin_city).strip().casefold())
        dest_city = city_lookup.get(str(rec.dest_city).strip().casefold())
        if origin_city is None or dest_city is None:
            rejects_rows.append({"row": row_num, "shipment_id": sid, "reason": "UNKNOWN_CITY"})
            continue

        status = _normalize_status(str(rec.status))
        if status not in VALID_STATUSES:
            rejects_rows.append({"row": row_num, "shipment_id": sid, "reason": "BAD_STATUS"})
            continue

        clean_rows.append(
            {
                "shipment_id": sid,
                "customer_phone": normalize_phone(rec.customer_phone),
                "carrier_code": carrier_code,
                "origin_city": origin_city,
                "dest_city": dest_city,
                "created_at": created_at,
                "promised_date": promised_date,
                "weight_kg": weight_kg,
                "cost": cost,
                "currency": str(rec.currency).strip().upper(),
                "status": status,
                "updated_at": updated_at,
            }
        )

    clean_df = pd.DataFrame(clean_rows, columns=CLEAN_COLUMNS)
    if len(clean_df):
        clean_df = clean_df.sort_values("shipment_id").reset_index(drop=True)

    rejects_df = pd.DataFrame(rejects_rows, columns=["row", "shipment_id", "reason"])
    if len(rejects_df):
        rejects_df = rejects_df.sort_values("row").reset_index(drop=True)

    return clean_df, rejects_df
