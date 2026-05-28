"""
scripts/generate_rxnorm_mapping.py
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
One-time script to generate the RXNORM.xlsx header mapping workbook
from the official NLM column definitions.

Run this ONCE to create mapping/RXNORM.xlsx before Stage 3 begins.

Usage:
    python scripts/generate_rxnorm_mapping.py

Output:
    mapping/RXNORM.xlsx — a workbook where each sheet = one .RRF file,
    and column A lists the exact header names in order.

Column definitions sourced from:
    https://www.nlm.nih.gov/research/umls/rxnorm/docs/2023/rxnorm_doco_full_2023-2.pdf
    (Table 1: RxNorm RRF File Descriptions)
"""

from pathlib import Path
import openpyxl

# ── RxNorm RRF column definitions ─────────────────────────────────────────────
# Source: NLM RxNorm Full Release Documentation
# Each key = .RRF filename, value = ordered list of column headers

RRF_COLUMNS: dict[str, list[str]] = {
    "RXNCONSO": [
        "RXCUI", "LAT", "TS", "LUI", "STT", "SUI", "ISPREF",
        "RXAUI", "SAUI", "SCUI", "SDUI", "SAB", "TTY", "CODE",
        "STR", "SRL", "SUPPRESS", "CVF",
    ],
    "RXNREL": [
        "RXCUI1", "RXAUI1", "STYPE1", "REL", "RXCUI2", "RXAUI2",
        "STYPE2", "RELA", "RUI", "SRUI", "SAB", "SL", "RG",
        "DIR", "SUPPRESS", "CVF",
    ],
    "RXNSAT": [
        "RXCUI", "LUI", "SUI", "RXAUI", "STYPE", "CODE", "ATUI",
        "SATUI", "ATN", "SAB", "ATV", "SUPPRESS", "CVF",
    ],
    "RXNATOMARCHIVE": [
        "RXAUI", "AUI", "STR", "ARCHIVE_TIMESTAMP", "CREATED_TIMESTAMP",
        "UPDATED_TIMESTAMP", "CODE", "IS_BRAND", "LAT", "LAST_RELEASED",
        "SAUI", "VSAB", "RXCUI", "SAB", "TTY", "MERGED_TO_RXCUI",
    ],
    "RXNCUICHANGES": [
        "RXAUI", "CODE", "SAB", "TTY", "STR", "OLD_RXCUI", "NEW_RXCUI",
    ],
    "RXNDOC": [
        "DOCKEY", "VALUE", "TYPE", "EXPL",
    ],
    "RXNSAB": [
        "VCUI", "RCUI", "VSAB", "RSAB", "SON", "SF", "SVER", "VSTART",
        "VEND", "IMETA", "RMETA", "SLC", "SCC", "SRL", "TFR", "CFR",
        "CXTY", "TTYL", "ATNL", "LAT", "CENC", "CURVER", "SABIN", "SSN", "SCIT",
    ],
    "RXNSTF": [
        "RXCUI", "RXAUI", "STYPE", "CODE", "ATUI", "STR",
    ],
    "RXNPROP": [
        "RXCUI", "PROPNAME", "PROPVALUE",
    ],
}


def generate_mapping_workbook(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.Workbook()
    # Remove default sheet
    default_sheet = wb.active
    wb.remove(default_sheet)

    for rrf_name, columns in RRF_COLUMNS.items():
        ws = wb.create_sheet(title=rrf_name)
        # Row 1: header label
        ws.cell(row=1, column=1, value="COLUMN_NAME")
        ws.cell(row=1, column=2, value="POSITION")
        # Rows 2+: columns in order
        for i, col in enumerate(columns, start=1):
            ws.cell(row=i + 1, column=1, value=col)
            ws.cell(row=i + 1, column=2, value=i)

    wb.save(output_path)
    print(f"✓ Written: {output_path}")
    print(f"  Sheets  : {list(RRF_COLUMNS.keys())}")
    print(f"  Total   : {sum(len(v) for v in RRF_COLUMNS.values())} column definitions")


if __name__ == "__main__":
    out = Path(__file__).parent.parent / "mapping" / "RXNORM.xlsx"
    generate_mapping_workbook(out)
