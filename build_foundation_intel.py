#!/usr/bin/env python3
"""Build a structured foundation grant-intelligence dataset from IRS 990-PF XML.

Output file name intentionally matches user request: ``founation_intel.csv``.

This script scans IRS TEOS index CSV files, pulls 990-PF XML filings, extracts
foundation metadata and grant recipient rows, flags higher-education grants by
keyword, and keeps collecting until a target number of unique foundations is met.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import OrderedDict

INDEX_URL_TEMPLATE = "https://apps.irs.gov/pub/epostcard/990/xml/{year}/index_{year}.csv"

HIGHER_ED_KEYWORDS = {
    "university",
    "college",
    "institute of technology",
    "community college",
    "school of medicine",
    "law school",
    "polytechnic",
    "state university",
    "technical college",
}

OUTPUT_COLUMNS = [
    "foundation_name",
    "foundation_ein",
    "tax_year",
    "tax_period",
    "return_type",
    "filing_url",
    "total_assets",
    "total_grants_paid",
    "recipient_name",
    "recipient_city",
    "recipient_state",
    "recipient_country",
    "grant_purpose",
    "grant_amount",
    "is_higher_education",
    "matched_keywords",
]


def _http_get(url: str, timeout: int = 60) -> str:
    """Fetch URL body as text (utf-8 with fallback replacement)."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "foundation-intel-builder/1.0 (+public IRS 990 data)",
            "Accept": "text/plain,text/csv,application/xml,*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _find_first_text(root: ET.Element, candidate_tags: list[str]) -> str:
    candidate_tags = set(candidate_tags)
    for el in root.iter():
        if _local_name(el.tag) in candidate_tags and el.text:
            txt = el.text.strip()
            if txt:
                return txt
    return ""


def _iter_elements(root: ET.Element, tag_name: str):
    for el in root.iter():
        if _local_name(el.tag) == tag_name:
            yield el


def _grant_rows_from_xml(xml_text: str) -> tuple[dict, list[dict]]:
    root = ET.fromstring(xml_text)

    foundation_name = _find_first_text(
        root,
        ["BusinessNameLine1Txt", "ReturnTs", "FilerName", "BusinessName"],
    )
    foundation_ein = _find_first_text(root, ["EIN", "FilerEIN"])
    tax_year = _find_first_text(root, ["TaxYr", "TaxYear"])
    tax_period = _find_first_text(root, ["TaxPeriodBeginDt", "TaxPeriodEndDt", "TaxPeriod"])
    return_type = _find_first_text(root, ["ReturnTypeCd", "ReturnType"])
    total_assets = _find_first_text(root, ["TotAssetsEOYAmt", "TotalAssetsEOYAmt", "TotAssetsEndYrAmt"])
    total_grants_paid = _find_first_text(
        root,
        ["ContriPaidDuringYearAmt", "GrantsAndContriPaidAmt", "ContributionsGiftsGrantsPaidAmt"],
    )

    meta = {
        "foundation_name": foundation_name,
        "foundation_ein": foundation_ein,
        "tax_year": tax_year,
        "tax_period": tax_period,
        "return_type": return_type,
        "total_assets": total_assets,
        "total_grants_paid": total_grants_paid,
    }

    grant_groups = list(_iter_elements(root, "GrantOrContributionPdDurYrGrp"))
    rows = []
    for grp in grant_groups:
        recipient_name = _find_first_text(grp, ["BusinessNameLine1Txt", "RecipientBusinessName", "RecipientNameBusiness"])
        recipient_city = _find_first_text(grp, ["CityNm", "RecipientUSAddressCityNm"])
        recipient_state = _find_first_text(grp, ["StateAbbreviationCd", "RecipientUSAddressStateAbbreviationCd"])
        recipient_country = _find_first_text(grp, ["CountryCd", "RecipientForeignAddressCountryCd"])
        purpose = _find_first_text(grp, ["PurposeOfGrantTxt", "PurposeOfGrantOrContributionTxt"])
        amount = _find_first_text(grp, ["Amt", "CashGrantAmt"])

        searchable = " ".join([recipient_name.lower(), purpose.lower()])
        matched = sorted(k for k in HIGHER_ED_KEYWORDS if k in searchable)

        row = {
            **meta,
            "recipient_name": recipient_name,
            "recipient_city": recipient_city,
            "recipient_state": recipient_state,
            "recipient_country": recipient_country,
            "grant_purpose": purpose,
            "grant_amount": amount,
            "is_higher_education": "1" if matched else "0",
            "matched_keywords": ";".join(matched),
        }
        rows.append(row)

    return meta, rows


def build_dataset(years: list[int], target_foundations: int, max_filings: int, sleep_seconds: float) -> list[dict]:
    output_rows: list[dict] = []
    unique_foundations = OrderedDict()
    filings_examined = 0

    for year in years:
        idx_url = INDEX_URL_TEMPLATE.format(year=year)
        try:
            csv_text = _http_get(idx_url)
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] failed index {idx_url}: {exc}", file=sys.stderr)
            continue

        reader = csv.DictReader(io.StringIO(csv_text))
        for rec in reader:
            if filings_examined >= max_filings:
                return output_rows

            return_type = (rec.get("RETURN_TYPE") or "").upper()
            if "990PF" not in return_type:
                continue

            filing_url = rec.get("URL")
            if not filing_url:
                continue

            filings_examined += 1
            try:
                xml_text = _http_get(filing_url)
                meta, grant_rows = _grant_rows_from_xml(xml_text)
            except (urllib.error.URLError, ET.ParseError, TimeoutError, ValueError) as exc:
                print(f"[warn] failed filing {filing_url}: {exc}", file=sys.stderr)
                continue
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] unexpected error {filing_url}: {exc}", file=sys.stderr)
                continue

            foundation_key = (meta.get("foundation_ein") or "", meta.get("foundation_name") or "")

            kept = 0
            for row in grant_rows:
                if row["is_higher_education"] == "1":
                    row["filing_url"] = filing_url
                    output_rows.append(row)
                    kept += 1

            if kept:
                unique_foundations[foundation_key] = True

            if len(unique_foundations) >= target_foundations:
                return output_rows

            if sleep_seconds:
                time.sleep(sleep_seconds)

    return output_rows


def write_csv(rows: list[dict], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in OUTPUT_COLUMNS})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--years", nargs="+", type=int, default=[2024, 2023, 2022])
    parser.add_argument("--target-foundations", type=int, default=1000)
    parser.add_argument("--max-filings", type=int, default=50000)
    parser.add_argument("--sleep-seconds", type=float, default=0.0)
    parser.add_argument("--output", default="founation_intel.csv")
    args = parser.parse_args()

    rows = build_dataset(
        years=args.years,
        target_foundations=args.target_foundations,
        max_filings=args.max_filings,
        sleep_seconds=args.sleep_seconds,
    )
    write_csv(rows, args.output)

    unique_foundations = {(r.get("foundation_ein"), r.get("foundation_name")) for r in rows}
    print(f"wrote {len(rows)} grant rows from {len(unique_foundations)} unique foundations to {args.output}")

    if len(unique_foundations) < args.target_foundations:
        print(
            "[warn] target foundations not reached. Consider adding older years or increasing --max-filings.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
