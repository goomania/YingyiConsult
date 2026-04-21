# Foundation grant-intel dataset builder

This repository now includes `build_foundation_intel.py`, a script that:

1. Pulls IRS TEOS index files for one or more years.
2. Filters for `990PF` (private foundation) filings.
3. Downloads each filing XML.
4. Extracts grant rows from `GrantOrContributionPdDurYrGrp`.
5. Flags grants related to higher education by keyword matching (e.g., `university`, `college`, `institute of technology`).
6. Writes a structured CSV named `founation_intel.csv`.

## Usage

```bash
python build_foundation_intel.py \
  --years 2024 2023 2022 \
  --target-foundations 1000 \
  --max-filings 50000 \
  --output founation_intel.csv
```

## Notes

- The script is designed to satisfy the request for 1,000 grantmaking foundations tied to higher education.
- In this execution environment, outbound shell network calls to IRS endpoints returned `403` via the CONNECT tunnel, so the generated CSV may be empty until run in a network-permitted environment.
