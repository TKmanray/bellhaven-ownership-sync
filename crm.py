"""Thin client for the CRM sandbox API."""
import requests

from config import API_BASE, API_TOKEN


class CRM:
    def __init__(self, token=API_TOKEN, base=API_BASE):
        if not token:
            raise SystemExit("Set BH_API_TOKEN (your CRM API token).")
        self.base = base
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}"})

    def _check(self, r):
        if r.status_code >= 400:
            raise RuntimeError(f"{r.request.method} {r.url} -> {r.status_code}: {r.text}")
        return r.json()

    def all_accounts(self):
        out, page = [], 1
        while True:
            d = self._check(self.s.get(f"{self.base}/accounts", params={"page": page, "page_size": 200}, timeout=30))
            out += d["data"]
            if len(out) >= d["total"] or not d["data"]:
                return out
            page += 1

    def get(self, account_id):
        return self._check(self.s.get(f"{self.base}/accounts/{account_id}", timeout=30))

    def patch(self, account_id, fields):
        return self._check(self.s.patch(f"{self.base}/accounts/{account_id}", json=fields, timeout=30))

    def create(self, fields):
        return self._check(self.s.post(f"{self.base}/accounts", json=fields, timeout=30))
