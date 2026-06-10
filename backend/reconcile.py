import os
import sys
import time
import json
import re
import datetime
import logging
from typing import List, Dict, Optional
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(levelname)s:%(name)s:%(message)s",
)
logger = logging.getLogger(__name__)


# ================================
# DATA CLASSES
# ================================
@dataclass
class Invoice:
    uuid: str
    reference: str
    amount: float
    customer: str
    group_uuid: str


@dataclass
class BankPayment:
    date: str
    customer: str
    description: str
    amount: float
    invoice_ids: List[str]


# ================================
# CONFIG
# ================================
class Config:
    def __init__(self):
        self.space_id      = os.getenv("ARCHIE_SPACE_ID")
        self.client_id     = os.getenv("ARCHIE_CLIENT_ID")
        self.client_secret = os.getenv("ARCHIE_CLIENT_SECRET")
        self.api_key       = os.getenv("ARCHIE_API_KEY")

        self.csv_file      = os.getenv("CSV_FILE", "statement.csv")
        self.days_lookback = int(os.getenv("DAYS_LOOKBACK", "90"))

        self.bank_transfer_account_uuid = os.getenv(
            "ARCHIE_BANK_TRANSFER_UUID",
            "0a876b3b-ca12-5952-8805-241523793499",
        )

        if not self.space_id:
            raise ValueError("Missing ARCHIE_SPACE_ID")
        if not (self.client_id and self.client_secret) and not self.api_key:
            raise ValueError(
                "Provide either ARCHIE_CLIENT_ID + ARCHIE_CLIENT_SECRET "
                "or a static ARCHIE_API_KEY"
            )


# ================================
# TOKEN MANAGER
# ================================
class TokenManager:
    EXPIRY_BUFFER = 60

    def __init__(self, client_id: str, client_secret: str, base_url: str):
        self.client_id     = client_id
        self.client_secret = client_secret
        self.base_url      = base_url
        self._token: Optional[str] = None
        self._expires_at: float    = 0.0

    def get(self) -> str:
        if self._token is None or time.time() >= self._expires_at - self.EXPIRY_BUFFER:
            self._fetch()
        return self._token

    def _fetch(self) -> None:
        resp = requests.post(
            f"{self.base_url}/authenticate",
            json={"client_id": self.client_id, "client_secret": self.client_secret},
            timeout=30,
        )
        logger.info(f"[AUTH] {resp.status_code}")
        resp.raise_for_status()
        data       = resp.json()
        expires_in = int(data.get("expires_in", 3600))
        self._token      = data["access_token"]
        self._expires_at = time.time() + expires_in
        expiry = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self._expires_at))
        logger.info(f"Token valid for {expires_in}s (until {expiry})")


# ================================
# ARCHIE CLIENT
# ================================
class ArchieClient:
    MAX_RETRIES     = 3
    PAYMENT_WORKERS = 4

    def __init__(self, config: Config):
        self.config   = config
        self.base_url = "https://api.archieapp.co/v1"
        self._session = requests.Session()
        self._session.headers["Content-Type"] = "application/json"

        if config.client_id and config.client_secret:
            self._token_mgr: Optional[TokenManager] = TokenManager(
                config.client_id, config.client_secret, self.base_url
            )
            logger.info("Auth: OAuth2 client-credentials")
        else:
            self._token_mgr = None
            self._session.headers["Authorization"] = f"Bearer {config.api_key}"
            logger.info("Auth: static API key")

    def _auth_header(self) -> dict:
        if self._token_mgr:
            return {"Authorization": f"Bearer {self._token_mgr.get()}"}
        return {}

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        """Single request helper: retries on 5xx / timeout / network error."""
        kwargs.setdefault("timeout", 30)
        extra_headers = kwargs.pop("headers", {})

        for attempt in range(1, self.MAX_RETRIES + 1):
            try:
                headers = {**self._auth_header(), **extra_headers}
                resp    = self._session.request(method, url, headers=headers, **kwargs)

                if resp.status_code == 429:
                    wait = int(resp.headers.get("Retry-After", 5))
                    logger.warning(f"Rate-limited — waiting {wait}s (attempt {attempt})")
                    time.sleep(wait)
                    continue

                if resp.status_code >= 500 and attempt < self.MAX_RETRIES:
                    logger.warning(f"Server error {resp.status_code}, retry {attempt}/{self.MAX_RETRIES}")
                    time.sleep(2 ** attempt)
                    continue

                return resp

            except requests.Timeout:
                logger.warning(f"Timeout attempt {attempt}/{self.MAX_RETRIES}: {url}")
                if attempt < self.MAX_RETRIES:
                    time.sleep(2 ** attempt)

            except requests.RequestException as exc:
                if attempt == self.MAX_RETRIES:
                    raise
                logger.warning(f"Network error attempt {attempt}: {exc}")
                time.sleep(2 ** attempt)

        raise requests.RequestException(f"All {self.MAX_RETRIES} retries exhausted: {url}")

    # ------------------------------------------------------------------
    def get_invoices(self) -> List[Invoice]:
        invoices   = []
        limit, offset, page = 100, 0, 0
        start_date = (
            datetime.date.today() - datetime.timedelta(days=self.config.days_lookback)
        ).strftime("%Y-%m-%dT00:00:00Z")

        logger.info(f"Fetching open invoices since {start_date}…")

        while page < 200:
            resp = self._request(
                "GET",
                f"{self.base_url}/spaces/{self.config.space_id}/invoices",
                params={
                    "limit":     limit,
                    "offset":    offset,
                    "status[]":  "open",
                    "startDate": start_date,
                },
            )
            resp.raise_for_status()
            data = resp.json().get("data", [])
            logger.info(f"  Page {page}: HTTP {resp.status_code} — {len(data)} invoices")

            if not data:
                break

            for inv in data:
                invoices.append(Invoice(
                    uuid=inv.get("uuid"),
                    reference=inv.get("reference", "").strip(),
                    amount=float(inv.get("price_with_discount_with_taxes", 0)),
                    customer=inv.get("billed_entity_name", ""),
                    group_uuid=(inv.get("group") or {}).get("uuid", ""),
                ))

            if len(data) < limit:
                break

            offset += limit
            page   += 1

        logger.info(f"Fetched {len(invoices)} invoices total")
        return invoices

    # ------------------------------------------------------------------
    def pay_invoice(
        self,
        invoice_uuid: str,
        amount: float,
        payment_date: str,
        emitter_uuid: str,
        note: str = "",
    ) -> bool:
        url = (
            f"{self.base_url}/spaces/{self.config.space_id}"
            f"/invoices/{invoice_uuid}/pay"
        )
        payload = {
            "payment_account": {
                "uuid":          self.config.bank_transfer_account_uuid,
                "creation_date": "2024-03-04T13:18:41.933Z",
                "update_date":   "2024-03-04T13:18:41.933Z",
                "href": (
                    f"/api/spaces/{self.config.space_id}"
                    f"/paymentAccounts/{self.config.bank_transfer_account_uuid}"
                ),
                "name": "Bank Transfer",
                "type": "bank-transfer",
            },
            "amount":        amount,
            "payment_date":  payment_date,
            "emitter_type":  "group",
            "emitter_uuid":  emitter_uuid,
            "currency":      "EUR",
            "note":          note,
        }

        try:
            resp = self._request("POST", url, json=payload)
            resp.raise_for_status()
            logger.info(f"  ✓ {invoice_uuid} → HTTP {resp.status_code}")
            return True
        except requests.HTTPError as exc:
            logger.error(
                f"  ✗ {invoice_uuid}: HTTP {exc.response.status_code} "
                f"— {exc.response.text[:200]}"
            )
            return False
        except requests.RequestException as exc:
            logger.error(f"  ✗ {invoice_uuid}: {exc}")
            return False


# ================================
# CSV PARSER
# ================================
class BankParser:

    @staticmethod
    def parse_csv(file: str) -> pd.DataFrame:
        for enc in ("utf-8", "cp1252", "latin-1"):
            try:
                df = pd.read_csv(
                    file,
                    sep=None,
                    engine="python",
                    encoding=enc,
                    on_bad_lines="skip",
                )
                logger.info(f"CSV loaded: {len(df)} rows (encoding: {enc})")
                return df
            except UnicodeDecodeError:
                pass
        raise ValueError("Could not decode CSV with any supported encoding")

    @staticmethod
    def extract_invoice_ids(text: str) -> List[str]:
        return list({
            m.upper()
            for m in re.findall(r'\bINV\d{4,6}\b', str(text), re.IGNORECASE)
        })

    @staticmethod
    def parse_payments(df: pd.DataFrame) -> List[BankPayment]:
        payments = []
        for idx, row in df.iterrows():
            try:
                date        = str(row.iloc[2]).strip()
                customer    = str(row.iloc[3]).strip()
                description = str(row.iloc[4]).strip()
                amount      = float(str(row.iloc[5]).replace(",", ".").replace(" ", ""))
                ids         = BankParser.extract_invoice_ids(description)
                if ids:
                    payments.append(BankPayment(date, customer, description, amount, ids))
            except Exception as exc:
                logger.warning(f"Skipping row {idx}: {exc}")
        logger.info(f"Parsed {len(payments)} payments with invoice IDs")
        return payments

    @staticmethod
    def normalize_date(s: str) -> str:
        for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
            try:
                return datetime.datetime.strptime(s.strip(), fmt).strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                pass
        return s


# ================================
# RECONCILIATION
# ================================
class Reconciler:
    PAYMENT_WORKERS = 4

    def __init__(self, config: Config):
        self.config = config
        self.client = ArchieClient(config)

    def run(self, dry_run: bool = False) -> Dict[str, List[Dict]]:
        invoices    = self.client.get_invoices()
        invoice_map = {inv.reference.lower(): inv for inv in invoices}

        df       = BankParser.parse_csv(self.config.csv_file)
        payments = BankParser.parse_payments(df)

        results = {"matched": [], "partial": [], "overpaid": [], "not_found": []}
        total   = len(payments)
        logger.info(f"Reconciling {total} payments against {len(invoices)} invoices…")

        # ── Phase 1: classify (no API calls) ──────────────────────────────
        for i, payment in enumerate(payments, 1):
            for ref in payment.invoice_ids:
                invoice = invoice_map.get(ref.lower())
                logger.info(f"[{i}/{total}] {ref} | {payment.customer} | €{payment.amount}")

                if not invoice:
                    logger.info(f"  → NOT FOUND")
                    results["not_found"].append({
                        "invoice_reference": ref,
                        "customer_bank":     payment.customer,
                        "amount":            payment.amount,
                        "date":              payment.date,
                    })
                    continue

                entry = {
                    "invoice_reference": invoice.reference,
                    "invoice_uuid":      invoice.uuid,
                    "_group_uuid":       invoice.group_uuid,
                    "_description":      payment.description,
                    "customer_archie":   invoice.customer,
                    "customer_bank":     payment.customer,
                    "invoice_amount":    invoice.amount,
                    "amount_paid":       payment.amount,
                    "date":              payment.date,
                    "paid_via_api":      False,
                    "api_error":         None,
                }

                if payment.amount == invoice.amount:
                    logger.info(f"  → MATCHED")
                    results["matched"].append(entry)
                elif payment.amount < invoice.amount:
                    logger.info(f"  → PARTIAL (owed €{invoice.amount})")
                    results["partial"].append(entry)
                else:
                    logger.info(f"  → OVERPAID (owed €{invoice.amount})")
                    results["overpaid"].append(entry)

        # ── Phase 2: pay matched invoices in parallel ──────────────────────
        if not dry_run and results["matched"]:
            self._pay_all(results["matched"])

        # Strip internal-only fields before output
        for category in ("matched", "partial", "overpaid"):
            for entry in results[category]:
                entry.pop("_group_uuid",  None)
                entry.pop("_description", None)

        paid_count = sum(1 for m in results["matched"] if m.get("paid_via_api"))
        logger.info("==== SUMMARY ====")
        logger.info(f"Matched:   {len(results['matched'])}  (paid: {paid_count})")
        logger.info(f"Partial:   {len(results['partial'])}")
        logger.info(f"Overpaid:  {len(results['overpaid'])}")
        logger.info(f"Not found: {len(results['not_found'])}")

        with open("invoice_match_results.json", "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)

        return results

    def _pay_all(self, matched: List[Dict]) -> None:
        n = len(matched)
        logger.info(f"Paying {n} invoices ({self.PAYMENT_WORKERS} parallel workers)…")

        def pay_one(entry: Dict, idx: int) -> None:
            ref = entry["invoice_reference"]
            logger.info(f"[PAY {idx}/{n}] {ref} €{entry['invoice_amount']} …")
            iso_date = BankParser.normalize_date(entry["date"])
            success  = self.client.pay_invoice(
                invoice_uuid=entry["invoice_uuid"],
                amount=entry["invoice_amount"],
                payment_date=iso_date,
                emitter_uuid=entry["_group_uuid"],
                note=f"Auto-reconciled: {entry['_description'][:200]}",
            )
            entry["paid_via_api"] = success
            if not success:
                entry["api_error"] = "See logs for error details"

        with ThreadPoolExecutor(max_workers=self.PAYMENT_WORKERS) as pool:
            futures = {
                pool.submit(pay_one, entry, idx): entry
                for idx, entry in enumerate(matched, 1)
            }
            for fut in as_completed(futures):
                try:
                    fut.result()
                except Exception as exc:
                    logger.error(f"Unexpected worker error: {exc}")


# ================================
# MAIN
# ================================
def main():
    dry_run    = "--dry-run" in sys.argv
    config     = Config()
    reconciler = Reconciler(config)
    results    = reconciler.run(dry_run=dry_run)

    logger.info("\nMatched details:")
    for m in results["matched"]:
        if m.get("paid_via_api"):
            status = "✓ PAID"
        elif m.get("api_error"):
            status = "✗ ERROR"
        else:
            status = "DRY-RUN"
        logger.info(
            f"[{status}] {m['invoice_reference']} | {m['customer_archie']} | "
            f"€{m['amount_paid']} | {m['date']} | {m['invoice_uuid']}"
        )


if __name__ == "__main__":
    main()
