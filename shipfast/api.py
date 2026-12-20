from __future__ import annotations

import datetime as dt
import time

import requests

RETRY_STATUSES = {429, 500, 502, 503, 504}


class ApiError(Exception):
    def __init__(self, status, message=""):
        super().__init__(f"API error {status}: {message}")
        self.status = status


class ApiClient:
    def __init__(self, base_url, api_key, timeout=2.0, max_retries=4, backoff=0.5, sleep=time.sleep):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self._rates_cache: dict[dt.date, dict] = {}

    def get_json(self, path, params=None):
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"X-API-Key": self.api_key}

        for attempt in range(self.max_retries + 1):
            try:
                resp = requests.get(url, params=params, headers=headers, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                if attempt == self.max_retries:
                    raise ApiError(None, str(exc)) from exc
                self.sleep(self.backoff * (2 ** attempt))
                continue

            if resp.status_code == 200:
                return resp.json()

            if resp.status_code in RETRY_STATUSES:
                if attempt == self.max_retries:
                    raise ApiError(resp.status_code, resp.text)
                retry_after = resp.headers.get("Retry-After")
                delay = float(retry_after) if retry_after is not None else self.backoff * (2 ** attempt)
                self.sleep(delay)
                continue

            raise ApiError(resp.status_code, resp.text)

    def get_rates(self, day: dt.date) -> dict:
        if day in self._rates_cache:
            return self._rates_cache[day]

        for offset in range(8):
            probe = day - dt.timedelta(days=offset)
            if probe in self._rates_cache:
                rates = self._rates_cache[probe]
                self._rates_cache[day] = rates
                return rates
            try:
                body = self.get_json("/rates", params={"date": probe.isoformat()})
            except ApiError as exc:
                if exc.status == 404:
                    continue
                raise
            rates = body["rates"]
            self._rates_cache[probe] = rates
            self._rates_cache[day] = rates
            return rates

        raise ApiError(404, f"no rates available within 7 days of {day}")

    def get_rate(self, day: dt.date, currency: str) -> float:
        code = currency.strip().upper()
        if code == "USD":
            return 1.0
        rates = self.get_rates(day)
        if code not in rates:
            raise ApiError(404, f"currency {code} not in rates for {day}")
        return float(rates[code])

    def get_all_customers(self) -> list:
        customers: list = []
        page = 1
        while True:
            body = self.get_json("/customers", params={"page": page})
            customers.extend(body.get("items", []))
            next_page = body.get("next_page")
            if next_page is None:
                break
            page = next_page
        return customers
