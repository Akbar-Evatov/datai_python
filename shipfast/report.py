from __future__ import annotations

import pandas as pd

REPORT_COLUMNS = [
    "carrier_code",
    "carrier_name",
    "shipments",
    "delivered",
    "on_time_rate",
    "avg_transit_hours",
    "revenue_usd",
]


def carrier_report(clean: pd.DataFrame, metrics: pd.DataFrame, carriers: list[dict], get_rate) -> pd.DataFrame:
    active = clean[clean["status"] != "cancelled"] if len(clean) else clean
    if len(active):
        joined = active.merge(metrics, on="shipment_id", how="left")
        grouped = {code: grp for code, grp in joined.groupby("carrier_code")}
    else:
        grouped = {}

    carrier_list = sorted(carriers, key=lambda c: c["code"].strip().upper())
    rows: list[dict] = []

    for carrier in carrier_list:
        code = carrier["code"].strip().upper()
        name = carrier["name"]
        sub = grouped.get(code)

        if sub is None or len(sub) == 0:
            rows.append(
                {
                    "carrier_code": code,
                    "carrier_name": name,
                    "shipments": 0,
                    "delivered": 0,
                    "on_time_rate": None,
                    "avg_transit_hours": None,
                    "revenue_usd": 0.0,
                }
            )
            continue

        shipments = len(sub)
        delivered = int(sub["delivered_at"].notna().sum())

        on_time_vals = [bool(v) for v in sub["on_time"] if v is not None and not pd.isna(v)]
        on_time_rate = round(sum(on_time_vals) / len(on_time_vals), 4) if on_time_vals else None

        transit_vals = [float(v) for v in sub["transit_hours"] if v is not None and not pd.isna(v)]
        avg_transit_hours = round(sum(transit_vals) / len(transit_vals), 2) if transit_vals else None

        rev_total = 0.0
        for rec in sub.itertuples(index=False):
            day = rec.created_at.date() if hasattr(rec.created_at, "date") else rec.created_at
            rate = float(get_rate(day, rec.currency))
            rev_total += float(rec.cost) / rate

        rows.append(
            {
                "carrier_code": code,
                "carrier_name": name,
                "shipments": shipments,
                "delivered": delivered,
                "on_time_rate": on_time_rate,
                "avg_transit_hours": avg_transit_hours,
                "revenue_usd": round(rev_total, 2),
            }
        )

    df = pd.DataFrame(rows, columns=REPORT_COLUMNS, dtype=object)
    if len(df):
        df["shipments"] = df["shipments"].astype(int)
        df["delivered"] = df["delivered"].astype(int)
        df["revenue_usd"] = df["revenue_usd"].astype(float)
    return df
