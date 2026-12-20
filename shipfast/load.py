from __future__ import annotations

import psycopg

DDL = """
CREATE SCHEMA IF NOT EXISTS shipfast;
CREATE TABLE IF NOT EXISTS shipfast.shipments (
    shipment_id    text PRIMARY KEY,
    customer_phone text,
    carrier_code   text NOT NULL,
    origin_city    text NOT NULL,
    dest_city      text NOT NULL,
    created_at     timestamp NOT NULL,
    promised_date  date,
    weight_kg      numeric(10,3) NOT NULL,
    cost           numeric(14,2) NOT NULL,
    currency       char(3) NOT NULL,
    status         text NOT NULL,
    updated_at     timestamp NOT NULL
);
"""

UPSERT_SQL = """
INSERT INTO shipfast.shipments (
    shipment_id,
    customer_phone,
    carrier_code,
    origin_city,
    dest_city,
    created_at,
    promised_date,
    weight_kg,
    cost,
    currency,
    status,
    updated_at
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
)
ON CONFLICT (shipment_id) DO UPDATE SET
    customer_phone = EXCLUDED.customer_phone,
    carrier_code   = EXCLUDED.carrier_code,
    origin_city    = EXCLUDED.origin_city,
    dest_city      = EXCLUDED.dest_city,
    created_at     = EXCLUDED.created_at,
    promised_date  = EXCLUDED.promised_date,
    weight_kg      = EXCLUDED.weight_kg,
    cost           = EXCLUDED.cost,
    currency       = EXCLUDED.currency,
    status         = EXCLUDED.status,
    updated_at     = EXCLUDED.updated_at
WHERE EXCLUDED.updated_at > shipfast.shipments.updated_at;
"""


def _py_val(val):
    if val is None:
        return None
    if hasattr(val, "to_pydatetime"):
        return val.to_pydatetime()
    if str(val) == "NaT" or (isinstance(val, float) and val != val):
        return None
    return val


def load_shipments(clean, dsn: str) -> None:
    rows = []
    if len(clean):
        for rec in clean.itertuples(index=False):
            phone = None if rec.customer_phone is None or (isinstance(rec.customer_phone, float) and rec.customer_phone != rec.customer_phone) else rec.customer_phone
            promised = _py_val(rec.promised_date)
            rows.append(
                (
                    rec.shipment_id,
                    phone,
                    rec.carrier_code,
                    rec.origin_city,
                    rec.dest_city,
                    _py_val(rec.created_at),
                    promised,
                    rec.weight_kg,
                    rec.cost,
                    rec.currency,
                    rec.status,
                    _py_val(rec.updated_at),
                )
            )

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
            if rows:
                cur.executemany(UPSERT_SQL, rows)
