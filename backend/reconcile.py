import os
import sys        # ← add this line
import time
import requests
import pandas as pd
import datetime
import logging
import re
from typing import List, Dict, Optional
from dataclasses import dataclass
import json
# ================================
# LOGGING
# ================================
logging.basicConfig(level=logging.INFO)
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
        self.api_key       = os.getenv("ARCHIE_API_KEY")   # fallback static key

        self.csv_file      = os.getenv("CSV_FILE", "statement.csv")
        self.days_lookback = int(os.getenv("DAYS_LOOKBACK", "90"))

        self.bank_transfer_account_uuid = os.getenv(
            "ARCHIE_BANK_TRANSFER_UUID",
            "0a876b3b-ca12-5952-8805-241523793499"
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
    """
    Handles OAuth2 client-credentials token lifecycle:
      - fetches a fresh token on first use
      - automatically re-authenticates when the token has expired
        (or is within EXPIRY_BUFFER_SECONDS of expiry)
    """
    EXPIRY_BUFFER_SECONDS = 60   # refresh 60 s before actual expiry

    def __init__(self, client_id: str, client_secret: str, base_url: str):
        self.client_id     = client_id
        self.client_secret = client_secret
        self.base_url      = base_url

        self._access_token:  Optional[str] = None
        self._refresh_token: Optional[str] = None
        self._expires_at:    float         = 0.0   # Unix epoch

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def is_expired(self) -> bool:
        """True when the token is absent or about to expire."""
        return time.time() >= (self._expires_at - self.EXPIRY_BUFFER_SECONDS)

    @property
    def token(self) -> str:
        """
        Always returns a valid access token.
        Fetches / refreshes transparently when needed.
        """
        if self._access_token is None or self.is_expired():
            self._refresh()
        return self._access_token

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _authenticate(self) -> None:
        """POST /authenticate with client_id + client_secret."""
        url = f"{self.base_url}/authenticate"
        payload = {
            "client_id":     self.client_id,
            "client_secret": self.client_secret,
        }
        resp = requests.post(url, json=payload, timeout=30)
        resp.raise_for_status()
        self._store(resp.json())
        logger.info("TokenManager: fetched new access token via /authenticate")

    def _refresh(self) -> None:
        """
        Try to use the refresh_token if we have one; fall back to a
        full re-authentication if that fails or no refresh token exists.

        Note: the current Archie docs only expose /authenticate.
        If a dedicated /token/refresh endpoint is added, swap it in here.
        """
        if self._refresh_token:
            try:
                # Re-authenticate (Archie may later support grant_type=refresh_token)
                self._authenticate()
                return
            except requests.HTTPError as exc:
                logger.warning(
                    f"TokenManager: refresh attempt failed ({exc}), "
                    "falling back to full re-authentication"
                )

        self._authenticate()

    def _store(self, data: dict) -> None:
        self._access_token  = data["access_token"]
        self._refresh_token = data.get("refresh_token")
        expires_in          = int(data.get("expires_in", 3600))
        self._expires_at    = time.time() + expires_in

        expiry_local = time.strftime("%H:%M:%S", time.localtime(self._expires_at))
        logger.info(
            f"TokenManager: token stored — valid for {expires_in}s "
            f"(expires at {expiry_local})"
        )


# ================================
# ARCHIE CLIENT
# ================================
class ArchieClient:
    def __init__(self, config: Config):
        self.config   = config
        self.base_url = "https://api.archieapp.co/v1"
        self.session  = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})

        # Prefer OAuth client-credentials; fall back to static Bearer key
        if config.client_id and config.client_secret:
            self._token_mgr: Optional[TokenManager] = TokenManager(
                config.client_id,
                config.client_secret,
                self.base_url,
            )
            logger.info("ArchieClient: using OAuth2 client-credentials flow")
        else:
            self._token_mgr = None
            self.session.headers["Authorization"] = f"Bearer {config.api_key}"
            logger.warning(
                "ArchieClient: using static API key — "
                "token auto-refresh is NOT available"
            )

    # ------------------------------------------------------------------
    def _auth_header(self) -> dict:
        """
        Returns a fresh Authorization header dict for every request.
        When using a static key the header is already set on the session,
        so we return an empty dict (no override needed).
        """
        if self._token_mgr:
            return {"Authorization": f"Bearer {self._token_mgr.token}"}
        return {}

    # ------------------------------------------------------------------
    def get_invoices(self) -> List[Invoice]:
        invoices = []
        limit, offset = 100, 0

        start_date = (
            datetime.date.today() - datetime.timedelta(days=self.config.days_lookback)
        ).strftime("%Y-%m-%dT00:00:00Z")

        while True:
            url    = f"{self.base_url}/spaces/{self.config.space_id}/invoices"
            params = {
                "limit":     limit,
                "offset":    offset,
                "status[]":  "open",
                "startDate": start_date,
            }

            response = self.session.get(url, params=params, headers=self._auth_header())
            response.raise_for_status()

            data = response.json().get("data", [])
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

        logger.info(f"Fetched {len(invoices)} invoices from Archie")
        return invoices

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

        logger.info(
            f"Paying invoice {invoice_uuid} | amount={amount} | date={payment_date}"
        )

        try:
            response = self.session.post(
                url, json=payload, headers=self._auth_header()
            )
            response.raise_for_status()
            logger.info(f"  ✓ Invoice {invoice_uuid} marked as paid")
            return True
        except requests.HTTPError as exc:
            logger.error(
                f"  ✗ Failed to pay invoice {invoice_uuid}: "
                f"{exc.response.status_code} {exc.response.text}"
            )
            return False


# ================================
# CSV PARSER
# ================================
class BankParser:

    @staticmethod
    def parse_csv(file: str) -> pd.DataFrame:
        for enc in ("utf-8", "cp1252", "latin-1"):
            try:
                logger.info(f"Trying encoding: {enc}")
                df = pd.read_csv(
                    file,
                    sep=None,
                    engine="python",
                    encoding=enc,
                    on_bad_lines="skip",
                )
                logger.info(f"Loaded CSV with {enc} ({len(df)} rows)")
                return df
            except UnicodeDecodeError:
                logger.warning(f"Failed with {enc}")
        raise ValueError("Could not decode CSV file")

    @staticmethod
    def extract_invoice_ids(text: str) -> List[str]:
        matches = re.findall(r'\bINV\d{4,6}\b', str(text), re.IGNORECASE)
        return list({m.upper() for m in matches})

    @staticmethod
    def parse_payments(df: pd.DataFrame) -> List[BankPayment]:
        payments = []
        for idx, row in df.iterrows():
            try:
                date        = str(row.iloc[2]).strip()
                customer    = str(row.iloc[3]).strip()
                description = str(row.iloc[4]).strip()
                amount      = float(str(row.iloc[5]).replace(",", ".").replace(" ", ""))

                invoice_ids = BankParser.extract_invoice_ids(description)
                if not invoice_ids:
                    continue

                payments.append(BankPayment(
                    date=date,
                    customer=customer,
                    description=description,
                    amount=amount,
                    invoice_ids=invoice_ids,
                ))
            except Exception as exc:
                logger.warning(f"Skipping row {idx}: {exc}")

        logger.info(f"Parsed {len(payments)} payments with invoice IDs")
        return payments

    @staticmethod
    def normalize_date(date_str: str) -> str:
        for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
            try:
                dt = datetime.datetime.strptime(date_str.strip(), fmt)
                return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                continue
        return date_str   # already ISO-ish


# ================================
# RECONCILIATION
# ================================
class Reconciler:
    def __init__(self, config: Config):
        self.config = config
        self.client = ArchieClient(config)

    def run(self, dry_run: bool = False) -> Dict[str, List[Dict]]:
        invoices     = self.client.get_invoices()
        invoice_map  = {inv.reference.lower(): inv for inv in invoices}

        df       = BankParser.parse_csv(self.config.csv_file)
        payments = BankParser.parse_payments(df)

        results = {"matched": [], "partial": [], "overpaid": [], "not_found": []}

        for payment in payments:
            for ref in payment.invoice_ids:
                key     = ref.lower()
                invoice = invoice_map.get(key)

                if not invoice:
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
                    "customer_archie":   invoice.customer,
                    "customer_bank":     payment.customer,
                    "invoice_amount":    invoice.amount,
                    "amount_paid":       payment.amount,
                    "date":              payment.date,
                    "paid_via_api":      False,
                    "api_error":         None,
                }

                if payment.amount == invoice.amount:
                    results["matched"].append(entry)
                    if not dry_run:
                        iso_date = BankParser.normalize_date(payment.date)
                        success  = self.client.pay_invoice(
                            invoice_uuid=invoice.uuid,
                            amount=invoice.amount,
                            payment_date=iso_date,
                            emitter_uuid=invoice.group_uuid,
                            note=f"Auto-reconciled: {payment.description[:200]}",
                        )
                        entry["paid_via_api"] = success
                        if not success:
                            entry["api_error"] = "See logs for HTTP error details"

                elif payment.amount < invoice.amount:
                    results["partial"].append(entry)
                else:
                    results["overpaid"].append(entry)

        paid_count = sum(1 for m in results["matched"] if m.get("paid_via_api"))
        logger.info("==== SUMMARY ====")
        logger.info(f"Matched:   {len(results['matched'])}  (API-paid: {paid_count})")
        logger.info(f"Partial:   {len(results['partial'])}")
        logger.info(f"Overpaid:  {len(results['overpaid'])}")
        logger.info(f"Not found: {len(results['not_found'])}")

        with open("invoice_match_results.json", "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)

        return results


# ================================
# MAIN
# ================================
def main():
    dry_run     = "--dry-run" in sys.argv
    config      = Config()
    reconciler  = Reconciler(config)
    results     = reconciler.run(dry_run=dry_run)

    logger.info("\nMatched invoice details:")
    for m in results["matched"]:
        if m.get("paid_via_api"):
            status = "✓ PAID"
        elif m.get("api_error"):
            status = "✗ ERROR"
        else:
            status = "DRY-RUN"

        logger.info(
            f"[{status}] {m['invoice_reference']} | {m['customer_archie']} | "
            f"{m['amount_paid']}€ | {m['date']} | {m['invoice_uuid']}"
        )


if __name__ == "__main__":
    main()