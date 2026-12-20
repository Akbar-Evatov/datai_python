import datetime as dt
import json
from decimal import Decimal

import pandas as pd
import pytest
import requests

from shipfast.api import ApiClient, ApiError
from shipfast.cleaning import clean_shipments
from shipfast.events import delivery_metrics, read_events
from shipfast.load import DDL, UPSERT_SQL, load_shipments
from shipfast.main import main
from shipfast.parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight
from shipfast.report import carrier_report


def test_parse_amount_rules():
    assert parse_amount("125 000") == Decimal("125000.00")
    assert parse_amount("1,250.50") == Decimal("1250.50")
    assert parse_amount("1.250,50") == Decimal("1250.50")
    assert parse_amount("98\u00a0000 so'm") == Decimal("98000.00")
    assert parse_amount("-12.5 USD") == Decimal("-12.50")
    assert parse_amount("125,000") == Decimal("125000.00")
    assert parse_amount("1.250.000") == Decimal("1250000.00")
    assert parse_amount(42) == Decimal("42.00")
    assert parse_amount(Decimal("9.5")) == Decimal("9.50")
    assert parse_amount("") is None
    assert parse_amount("  -  ") is None
    assert parse_amount("None") is None

    for bad in ("12.3456", "1234,000", "abc", Decimal("1.234"), True):
        with pytest.raises(ValueError):
            parse_amount(bad)


def test_parse_datetime_and_date_rules():
    assert parse_datetime("2026-11-03 14:22") == dt.datetime(2026, 11, 3, 14, 22)
    assert parse_datetime("11/03/2026 14:22:05") == dt.datetime(2026, 11, 3, 14, 22, 5)
    assert parse_datetime("2026-11-11T04:16:56+03:00") == dt.datetime(2026, 11, 11, 6, 16, 56)
    assert parse_datetime("1795879181") == dt.datetime(2026, 11, 28, 20, 19, 41)
    assert parse_datetime("  ") is None

    for bad in ("2026-11-03", "31.11.2026 10:00", "not-a-date"):
        with pytest.raises(ValueError):
            parse_datetime(bad)

    assert parse_date("2026-11-05") == dt.date(2026, 11, 5)
    assert parse_date("05.11.2026") == dt.date(2026, 11, 5)
    assert parse_date("") is None
    with pytest.raises(ValueError):
        parse_date("2026/11/05")


def test_parse_weight_and_phone_rules():
    assert parse_weight("1,5") == 1.5
    assert parse_weight("2.25 kg") == 2.25
    assert parse_weight("0.7KG") == 0.7
    assert parse_weight("1500 g") == 1.5
    assert parse_weight("") is None
    with pytest.raises(ValueError):
        parse_weight("1.5 lb")

    assert normalize_phone("+998 90 123 45 67") == "+998901234567"
    assert normalize_phone("8 90 123-45-67") == "+998901234567"
    assert normalize_phone("(93) 111 22 33") == "+998931112233"
    assert normalize_phone("12345") is None
    assert normalize_phone(None) is None


def test_clean_shipments_dedup_and_validation_order():
    carriers = [{"code": "SWF", "name": "Swift"}]
    cities = {"Tashkent": ["toshkent"], "Samarkand": ["samarqand"]}
    raw = pd.DataFrame(
        [
            {
                "shipment_id": " ",
                "customer_phone": "901234567",
                "carrier_code": "SWF",
                "origin_city": "Tashkent",
                "dest_city": "Samarkand",
                "created_at": "2026-11-01 10:00",
                "promised_date": "",
                "weight_kg": "1.0",
                "cost": "10.00",
                "currency": "usd",
                "status": "created",
                "updated_at": "2026-11-01 11:00:00",
            },
            {
                "shipment_id": "SF-1",
                "customer_phone": "901234567",
                "carrier_code": "SWF",
                "origin_city": "toshkent",
                "dest_city": "samarqand",
                "created_at": "2026-11-01 10:00",
                "promised_date": "2026-11-03",
                "weight_kg": "2 kg",
                "cost": "10.00",
                "currency": "usd",
                "status": "in-transit",
                "updated_at": "2026-11-01 11:00:00",
            },
            {
                "shipment_id": "SF-1",
                "customer_phone": "bad",
                "carrier_code": " swf ",
                "origin_city": "Tashkent",
                "dest_city": "Samarqand",
                "created_at": "2026-11-01 10:00",
                "promised_date": "",
                "weight_kg": "2.5",
                "cost": "$15.00",
                "currency": " usd ",
                "status": "Canceled",
                "updated_at": "2026-11-01 11:00:00",
            },
            {
                "shipment_id": "SF-2",
                "customer_phone": "901234567",
                "carrier_code": "BAD",
                "origin_city": "Unknown",
                "dest_city": "Tashkent",
                "created_at": "bad",
                "promised_date": "",
                "weight_kg": "-1",
                "cost": "0",
                "currency": "USD",
                "status": "bad",
                "updated_at": "2026-11-01 12:00:00",
            },
        ]
    )

    clean, rejects = clean_shipments(raw, carriers, cities)
    assert len(clean) == 1
    row = clean.iloc[0]
    assert row["shipment_id"] == "SF-1"
    assert row["customer_phone"] is None
    assert row["carrier_code"] == "SWF"
    assert row["status"] == "cancelled"
    assert row["currency"] == "USD"
    assert row["promised_date"] is None

    assert rejects.to_dict("records") == [
        {"row": 1, "shipment_id": "", "reason": "MISSING_ID"},
        {"row": 4, "shipment_id": "SF-2", "reason": "BAD_DATE"},
    ]


def test_events_and_delivery_metrics(tmp_path):
    (tmp_path / "2026-11-01.jsonl").write_text(
        "\n".join(
            [
                "",
                "not-json",
                json.dumps([1, 2]),
                json.dumps({"event_id": "E1", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-01T08:00:00+05:00"}),
                json.dumps({"event_id": "E2", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-02T12:00:00+05:00"}),
                json.dumps({"event_id": "E3", "shipment_id": "SF-2", "type": "delivered", "ts": "2026-11-02T12:00:00+05:00"}),
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "2026-11-02.jsonl").write_text(
        json.dumps({"event_id": "E2", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-02T12:00:00+05:00"}),
        encoding="utf-8",
    )
    (tmp_path / "notes.txt").write_text("ignore me", encoding="utf-8")

    events_df, stats = read_events(tmp_path)
    assert stats == {"files": 2, "lines": 6, "bad_lines": 2, "duplicates": 1, "events": 3}

    clean = pd.DataFrame(
        [
            {
                "shipment_id": "SF-1",
                "created_at": dt.datetime(2026, 11, 1, 10, 0),
                "promised_date": dt.date(2026, 11, 2),
                "status": "in_transit",
            },
            {
                "shipment_id": "SF-2",
                "created_at": dt.datetime(2026, 11, 1, 10, 0),
                "promised_date": dt.date(2026, 11, 2),
                "status": "cancelled",
            },
        ]
    )
    metrics = delivery_metrics(clean, events_df)
    r1 = metrics[metrics["shipment_id"] == "SF-1"].iloc[0]
    assert r1["delivered_at"] == dt.datetime(2026, 11, 2, 12, 0)
    assert r1["transit_hours"] == 26.0
    assert r1["on_time"] is True

    r2 = metrics[metrics["shipment_id"] == "SF-2"].iloc[0]
    assert r2["delivered_at"] is None
    assert r2["on_time"] is None


def test_api_client_retries_cache_and_errors(monkeypatch):
    calls = []
    sleeps = []

    class FakeResp:
        def __init__(self, status_code, body=None, headers=None):
            self.status_code = status_code
            self._body = body or {}
            self.headers = headers or {}
            self.text = json.dumps(self._body)

        def json(self):
            return self._body

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append((url, params, headers, timeout))
        if url.endswith("/rates"):
            day = params["date"]
            if day == "2026-11-08":
                return FakeResp(404)
            if day == "2026-11-07":
                if len([c for c in calls if c[1] == {"date": "2026-11-07"}]) == 1:
                    return FakeResp(429, headers={"Retry-After": "3"})
                return FakeResp(200, {"rates": {"UZS": 12800.0}})
        if url.endswith("/fail-timeout"):
            raise requests.Timeout("timed out")
        return FakeResp(401)

    monkeypatch.setattr(requests, "get", fake_get)
    client = ApiClient("http://api.test", "k1", max_retries=2, backoff=0.5, sleep=sleeps.append)

    assert client.get_rate(dt.date(2026, 11, 8), "USD") == 1.0
    assert calls == []

    assert client.get_rate(dt.date(2026, 11, 8), "UZS") == 12800.0
    assert sleeps == [3.0]
    before = len(calls)
    assert client.get_rate(dt.date(2026, 11, 8), "UZS") == 12800.0
    assert len(calls) == before

    with pytest.raises(ApiError) as err_401:
        client.get_json("/auth")
    assert err_401.value.status == 401

    with pytest.raises(ApiError) as err_to:
        client.get_json("/fail-timeout")
    assert err_to.value.status is None


def test_carrier_report_and_load_shipments(monkeypatch):
    carriers = [{"code": "BRQ", "name": "Barq"}, {"code": "SWF", "name": "Swift"}]
    clean = pd.DataFrame(
        [
            {
                "shipment_id": "SF-1",
                "carrier_code": "SWF",
                "created_at": dt.datetime(2026, 11, 1, 10, 0),
                "cost": Decimal("12800.00"),
                "currency": "UZS",
                "status": "delivered",
            },
            {
                "shipment_id": "SF-2",
                "carrier_code": "SWF",
                "created_at": dt.datetime(2026, 11, 1, 10, 0),
                "cost": Decimal("50.00"),
                "currency": "USD",
                "status": "cancelled",
            },
        ]
    )
    metrics = pd.DataFrame(
        [
            {"shipment_id": "SF-1", "delivered_at": dt.datetime(2026, 11, 1, 15, 0), "transit_hours": 5.0, "on_time": True},
            {"shipment_id": "SF-2", "delivered_at": None, "transit_hours": None, "on_time": None},
        ]
    )
    rep = carrier_report(clean, metrics, carriers, lambda d, c: 1.0 if c == "USD" else 12800.0)
    assert list(rep["carrier_code"]) == ["BRQ", "SWF"]
    brq = rep.iloc[0]
    assert brq["shipments"] == 0
    assert brq["on_time_rate"] is None
    assert brq["revenue_usd"] == 0.0
    swf = rep.iloc[1]
    assert swf["shipments"] == 1
    assert swf["delivered"] == 1
    assert swf["revenue_usd"] == 1.0

    executed = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql):
            executed.append(("execute", sql))

        def executemany(self, sql, rows):
            executed.append(("executemany", sql, list(rows)))

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return FakeCursor()

    monkeypatch.setattr("shipfast.load.psycopg.connect", lambda dsn: FakeConn())
    full_clean = pd.DataFrame(
        [
            {
                "shipment_id": "SF-1",
                "customer_phone": None,
                "carrier_code": "SWF",
                "origin_city": "Tashkent",
                "dest_city": "Samarkand",
                "created_at": dt.datetime(2026, 11, 1, 10, 0),
                "promised_date": None,
                "weight_kg": 1.5,
                "cost": Decimal("10.00"),
                "currency": "USD",
                "status": "delivered",
                "updated_at": dt.datetime(2026, 11, 1, 12, 0),
            }
        ]
    )
    load_shipments(full_clean, "postgresql://fake")
    assert executed[0][1] == DDL
    assert executed[1][0] == "executemany"
    assert executed[1][1] == UPSERT_SQL
    assert executed[1][2][0][1] is None
    assert executed[1][2][0][6] is None


def test_end_to_end_cli(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    (data_dir / "events").mkdir(parents=True)
    (data_dir / "carriers.json").write_text(
        json.dumps({"carriers": [{"code": "SWF", "name": "Swift"}]}), encoding="utf-8"
    )
    (data_dir / "cities.json").write_text(json.dumps({"Tashkent": [], "Samarkand": []}), encoding="utf-8")
    (data_dir / "shipments.csv").write_text(
        "shipment_id,customer_phone,carrier_code,origin_city,dest_city,created_at,promised_date,weight_kg,cost,currency,status,updated_at\n"
        "SF-1,901234567,SWF,Tashkent,Samarkand,2026-11-01 10:00,2026-11-02,1.5,10.00,USD,delivered,2026-11-01 12:00:00\n",
        encoding="utf-8",
    )
    (data_dir / "events" / "2026-11-01.jsonl").write_text(
        json.dumps({"event_id": "E1", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-01T15:00:00+05:00"}),
        encoding="utf-8",
    )

    class FakeResp:
        status_code = 200
        headers = {}

        def __init__(self, body):
            self._body = body
            self.text = ""

        def json(self):
            return self._body

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, **kw: FakeResp({"items": [{"id": 1}], "page": 1, "next_page": None})
        if url.endswith("/customers")
        else FakeResp({"rates": {"USD": 1.0}}),
    )

    out_dir = tmp_path / "out"
    rc = main(["--data", str(data_dir), "--out", str(out_dir), "--api-url", "http://x", "--api-key", "k"])
    assert rc == 0
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["rows_read"] == 1
    assert summary["clean"] == 1
    assert summary["rejected"] == 0
    assert summary["customers"] == 1
