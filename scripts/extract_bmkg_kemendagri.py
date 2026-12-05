"""Extract Bandung Raya identities/counts from a reviewed Kemendagri PDF.

This optional evidence tool uses PyMuPDF (not a collector dependency). Output
is a transcription candidate: check page references and source independently.
"""

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data.bmkg.nowcast import PARENTS
from src.data.bmkg.storage import csv_bytes, digest, json_bytes, publish


PARENT_NAMES = {"32.04": "Kabupaten Bandung", "32.17": "Kabupaten Bandung Barat",
                "32.73": "Kota Bandung", "32.77": "Kota Cimahi"}
PREFIX = r"32\.(?:04|17|73|77)\.\d{2}"
CODED_ROW = re.compile(rf"^({PREFIX})(?:\.([123]\d{{3}}))?[ \t]*$", re.M)


def extract(document):
    villages, totals, details = [], [], []
    for page in document:
        text = page.get_text().replace("\r", "")
        for match in CODED_ROW.finditer(text):
            district, suffix = match.groups()
            code = f"{district}.{suffix}" if suffix else district
            adm2 = district.rsplit(".", 1)[0]
            # The detail tables put the row number either on its own line
            # (desas) or in front of the name (kelurahans).
            tail = text[match.end():].lstrip("\n")
            base = {"adm1_code": "32", "adm1_name": "Jawa Barat", "adm2_code": adm2,
                    "adm2_name": PARENT_NAMES[adm2], "adm3_code": district, "source_page": page.number + 1}
            if suffix:
                fields = re.match(r"^[ \t]*(?:\n[ \t]*)*(\d{1,3})(?:[ \t]+|\n)[ \t]*([^\d\n][^\n]*)", tail)
                if fields:
                    village = fields[2].strip()
                    # The 2022 and 2025 annexes wrap this name within the same cell.
                    if (code == "32.73.24.1002" and village == "Cisaranten Bina"
                            and re.match(r"\n[ \t]*Harapan[ \t]*(?:\n|$)", tail[fields.end():])):
                        village += " Harapan"
                    villages.append({**base, "adm4_code": code, "desa_kelurahan_name": village})
            elif "KECAMATAN" in text and "IBUKOTA" in text:
                fields = re.match(r"^([^\d\n][^\n]*)\n((?:[ \t]{3,}\d+[ \t]*\n){1,2})", tail)
                if fields:
                    totals.append({**base, "kecamatan_name": fields[1].strip(),
                                   "expected_adm4": sum(map(int, fields[2].split()))})
            elif "KELURAHAN" in text:
                fields = re.match(r"^[ \t]*\d{1,3}[ \t]+([^\n]+)\n[ \t]*([-0-9]+)\n[ \t]*([-0-9]+)", tail)
                if fields:
                    details.append({**base, "kecamatan_name": fields[1].strip(),
                                    "expected_adm4": sum(int(v) for v in fields.groups()[1:] if v != "-")})
    parent_names = {r["adm3_code"]: r["kecamatan_name"] for r in details}
    for row in villages:
        row["kecamatan_name"] = parent_names.get(row["adm3_code"])
    return villages, totals, details


def main():
    import pymupdf

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pdf", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--version", choices=["historical", "current"], required=True)
    args = p.parse_args()
    body = args.pdf.read_bytes()
    with pymupdf.open(stream=body, filetype="pdf") as document:
        villages, totals, details = extract(document)
    base = ["adm1_code", "adm1_name", "adm2_code", "adm2_name", "adm3_code", "kecamatan_name", "source_page"]
    files = {
        f"{args.version}_adm4.csv": csv_bytes(villages, base + ["adm4_code", "desa_kelurahan_name"]),
        f"{args.version}_counts.csv": csv_bytes(totals, base + ["expected_adm4"]),
        f"{args.version}_detail_headers.csv": csv_bytes(details, base + ["expected_adm4"]),
        "extraction.json": json_bytes({
            "pdf_sha256": digest(body), "districts_expected_by_parent": PARENTS, "identity_rows": len(villages),
            "summary_rows": len(totals), "detail_parent_rows": len(details), "status": "REVIEW_REQUIRED",
        }),
    }
    print(publish(args.output.parent, args.output.name, files))


if __name__ == "__main__":
    main()
