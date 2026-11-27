"""Import de relevés CSV / OFX / QIF exportés depuis n'importe quelle banque.

Fonctionne avec les exports des banques françaises (séparateur « ; », virgule décimale,
dates JJ/MM/AAAA, colonnes Débit/Crédit séparées…) comme avec les formats internationaux.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime

from ..categorizer import normalize

DATE_FORMATS = ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d", "%m/%d/%Y", "%Y%m%d")

_DATE_COLS = ["date operation", "date d operation", "date de l operation", "date comptable", "date",
              "date valeur", "date de valeur", "booking date", "transaction date"]
_LABEL_COLS = ["libelle", "libelle operation", "libelle simplifie", "libelle de l operation", "description",
               "intitule", "detail", "details", "operation", "nature de l operation", "label", "payee", "memo"]
_AMOUNT_COLS = ["montant", "montant eur", "montant euros", "montant en euros", "montant(eur)", "amount", "valeur"]
_DEBIT_COLS = ["debit", "debit euros", "debit eur", "montant debit", "withdrawal", "sortie"]
_CREDIT_COLS = ["credit", "credit euros", "credit eur", "montant credit", "deposit", "entree"]


class ImportErreur(ValueError):
    pass


def parse_date(value: str) -> str:
    value = value.strip().split(" ")[0].split("T")[0]
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ImportErreur(f"Date non reconnue : {value!r}")


def parse_amount(value: str) -> float | None:
    v = value.strip().replace(" ", "").replace(" ", "").replace("€", "").replace("EUR", "")
    if not v:
        return None
    negative = v.startswith("(") and v.endswith(")")
    v = v.strip("()")
    if "," in v and "." in v:
        # 1.234,56 (FR) ou 1,234.56 (EN) : le dernier séparateur est le décimal
        if v.rfind(",") > v.rfind("."):
            v = v.replace(".", "").replace(",", ".")
        else:
            v = v.replace(",", "")
    elif "," in v:
        v = v.replace(",", ".")
    try:
        n = float(v)
    except ValueError:
        return None
    return -n if negative else n


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _find(headers: list[str], candidates: list[str]) -> int | None:
    norm = [normalize(h).strip() for h in headers]
    for cand in candidates:
        if cand in norm:
            return norm.index(cand)
    for cand in candidates:
        for i, h in enumerate(norm):
            if h.startswith(cand):
                return i
    return None


def parse_csv(text: str) -> list[dict]:
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        raise ImportErreur("Fichier vide")
    sample = "\n".join(lines[:20])
    delimiter = max([";", ",", "\t", "|"], key=sample.count)
    reader = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter))

    # Certaines banques mettent quelques lignes d'en-tête (n° de compte, solde…) avant le tableau.
    header_idx = None
    for i, row in enumerate(reader[:30]):
        if _find(row, _DATE_COLS) is not None and (
            _find(row, _AMOUNT_COLS) is not None or _find(row, _DEBIT_COLS) is not None
        ):
            header_idx = i
            break
    if header_idx is None:
        raise ImportErreur(
            "Impossible de trouver les colonnes Date / Montant. "
            "Vérifiez que le fichier contient une ligne d'en-tête."
        )
    headers = reader[header_idx]
    i_date = _find(headers, _DATE_COLS)
    i_label = _find(headers, _LABEL_COLS)
    i_amount = _find(headers, _AMOUNT_COLS)
    i_debit = _find(headers, _DEBIT_COLS)
    i_credit = _find(headers, _CREDIT_COLS)

    txs = []
    for row in reader[header_idx + 1:]:
        if len(row) <= i_date or not row[i_date].strip():
            continue
        try:
            date = parse_date(row[i_date])
        except ImportErreur:
            continue  # ligne de total, de solde…
        amount = None
        if i_amount is not None and i_amount < len(row):
            amount = parse_amount(row[i_amount])
        if amount is None and (i_debit is not None or i_credit is not None):
            debit = parse_amount(row[i_debit]) if i_debit is not None and i_debit < len(row) else None
            credit = parse_amount(row[i_credit]) if i_credit is not None and i_credit < len(row) else None
            if debit:
                amount = -abs(debit)
            elif credit:
                amount = abs(credit)
        if amount is None:
            continue
        label = row[i_label].strip() if i_label is not None and i_label < len(row) else ""
        if not label:
            label = " ".join(c for j, c in enumerate(row) if j not in (i_date, i_amount, i_debit, i_credit)).strip()
        txs.append({"date": date, "amount": amount, "label": " ".join(label.split()) or "Opération"})
    if not txs:
        raise ImportErreur("Aucune opération trouvée dans le fichier.")
    return txs


def _ofx_tag(block: str, tag: str) -> str | None:
    m = re.search(rf"<{tag}>([^<\r\n]*)", block, re.IGNORECASE)
    return m.group(1).strip() if m else None


def parse_ofx(text: str) -> list[dict]:
    blocks = re.findall(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|(?=</BANKTRANLIST>))", text, re.S | re.I)
    txs = []
    for b in blocks:
        dt = _ofx_tag(b, "DTPOSTED")
        amt = _ofx_tag(b, "TRNAMT")
        if not dt or amt is None:
            continue
        amount = parse_amount(amt)
        if amount is None:
            continue
        name = _ofx_tag(b, "NAME") or ""
        memo = _ofx_tag(b, "MEMO") or ""
        label = name if not memo or memo in name else f"{name} {memo}".strip()
        txs.append({
            "date": parse_date(dt[:8]),
            "amount": amount,
            "label": label or "Opération",
            "external_id": _ofx_tag(b, "FITID"),
        })
    if not txs:
        raise ImportErreur("Aucune opération trouvée dans le fichier OFX.")
    return txs


def parse_qif(text: str) -> list[dict]:
    txs, cur = [], {}
    for line in text.splitlines():
        if not line:
            continue
        code, val = line[0], line[1:].strip()
        if code == "D":
            cur["date"] = parse_date(val.replace("'", "/"))
        elif code in ("T", "U"):
            cur["amount"] = parse_amount(val)
        elif code == "P":
            cur["label"] = val
        elif code == "M" and "label" not in cur:
            cur["label"] = val
        elif code == "^":
            if "date" in cur and cur.get("amount") is not None:
                cur.setdefault("label", "Opération")
                txs.append(cur)
            cur = {}
    if not txs:
        raise ImportErreur("Aucune opération trouvée dans le fichier QIF.")
    return txs


def parse_file(filename: str, data: bytes) -> list[dict]:
    text = _decode(data)
    name = filename.lower()
    if name.endswith((".ofx", ".qfx")) or "<OFX>" in text.upper()[:2000]:
        return parse_ofx(text)
    if name.endswith(".qif") or text.lstrip().startswith("!Type"):
        return parse_qif(text)
    return parse_csv(text)
