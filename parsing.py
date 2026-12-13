"""Conservative whole-cell grammars. No AI, network access, or word-count typing."""
import re
import unicodedata
from decimal import Decimal

N = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
MISSING = {"", "n/a", "na", "not specified", "unknown", "-", "—"}
UNITS = {
    "W": ("W", Decimal(1)), "mW": ("W", Decimal("0.001")),
    "V": ("V", Decimal(1)), "mV": ("V", Decimal("0.001")),
    "GB": ("GB", Decimal(1)), "MB": ("GB", Decimal("0.001")), "TB": ("GB", Decimal(1000)),
    "GiB": ("GiB", Decimal(1)), "MiB": ("GiB", Decimal(1) / 1024),
    "GB/s": ("GB/s", Decimal(1)), "GbE": ("Gbit/s", Decimal(1)),
    "Gbps": ("Gbit/s", Decimal(1)), "Gbit/s": ("Gbit/s", Decimal(1)),
    "°C": ("°C", Decimal(1)), "°F": ("°C", Decimal(1)),
    "g": ("g", Decimal(1)), "kg": ("g", Decimal(1000)),
    "mm": ("mm", Decimal(1)), "cm": ("mm", Decimal(10)),
    "TOPS": ("TOPS", Decimal(1)), "TFLOPS": ("TFLOPS", Decimal(1)),
}
U = "(?:" + "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True)) + ")"
STANDARD = r"(?:IEC|EN)\s+\d+(?:-\d+)+|MIL-STD-\d+[A-Z]?"


def clean(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").split())


def number(value):
    result = Decimal(value.replace(",", ""))
    return int(result) if result == result.to_integral_value() else float(result)


def normalized(value, unit):
    val = Decimal(str(value))
    if unit == "°F":
        val = (val - 32) * 5 / 9
        target = "°C"
    else:
        target, factor = UNITS[unit]
        val *= factor
    return {"value": int(val) if val == val.to_integral_value() else float(val), "unit": target}


def result(kind, parsed, status="parsed", warning=None):
    return {"kind": kind, "parsed": parsed, "parse_status": status,
            "warnings": [warning] if warning else []}


def unsupported(kind, text):
    return result(kind, None, "unparsed", "Value does not match the documented whole-cell grammar: " + text)


def parse_quantity(text, implied):
    m = re.fullmatch(rf"({N})\s*({U})?", text)
    if not m:
        return None
    unit = m[2] or implied
    if unit not in UNITS:
        return None
    # Unit compatibility is validated before any conversion.
    expected = UNITS.get(implied, (implied,))[0]
    actual = UNITS[unit][0]
    if implied and actual != expected and not (implied == "GB" and actual == "GiB"):
        return None
    val = number(m[1])
    return {"value": val, "unit": unit, "normalized": normalized(val, unit)}


def parse_range(text, implied):
    m = re.fullmatch(rf"({N})\s*({U})?\s*(?:[-–—~]|to)\s*({N})\s*({U})?", text)
    if not m:
        return None
    lo, u1, hi, u2 = m.groups()
    u1, u2 = u1 or u2 or implied, u2 or u1 or implied
    left, right = parse_quantity(lo + " " + u1, implied), parse_quantity(hi + " " + u2, implied)
    if not left or not right or left["normalized"]["unit"] != right["normalized"]["unit"]:
        return None
    if left["normalized"]["value"] > right["normalized"]["value"]:
        return None
    return {"lower": left["normalized"]["value"], "upper": right["normalized"]["value"],
            "unit": left["normalized"]["unit"], "source_endpoints": [left, right]}


def parse_test(text, kind):
    refs = text.split("/")
    if refs and all(re.fullmatch(STANDARD, x.strip()) for x in refs):
        return result(kind, {"references": [{"standard": x.strip()} for x in refs]})
    m = re.fullmatch(rf"({STANDARD}), Method ([\d.]+), (?:(?:Procedure ([IVX]+)), )?(Category [\w]+|Procedure [IVX]+)", text)
    if m:
        detail = {"standard": m[1], "method": m[2]}
        if m[3]:
            detail["procedure"] = m[3]
        name, val = m[4].split(" ", 1)
        detail[name.lower()] = val
        return result(kind, {"references": [detail]})
    if kind == "shock":
        m = re.fullmatch(rf"({N})\s*G, ({STANDARD}), (half sine), ({N}) ms duration", text)
        if m:
            return result(kind, {"acceleration": {"value": number(m[1]), "unit": "G"},
                                 "references": [{"standard": m[2]}], "waveform": m[3],
                                 "duration": {"value": number(m[4]), "unit": "ms"}})
        m = re.fullmatch(rf"({N})\s*G peak acceleration \(({N}) msec\)", text)
        if m:
            return result(kind, {"acceleration": {"value": number(m[1]), "unit": "G", "basis": "peak"},
                                 "duration": {"value": number(m[2]), "unit": "ms"}})
    if kind == "vibration":
        m = re.fullmatch(rf"({N}) Grms, ({STANDARD}), random, ({N})\s*~\s*({N}) Hz, ({N}) hr/axis", text)
        if m:
            return result(kind, {"acceleration": {"value": number(m[1]), "unit": "Grms"},
                                 "references": [{"standard": m[2]}], "test_type": "random",
                                 "frequency": {"lower": number(m[3]), "upper": number(m[4]), "unit": "Hz"},
                                 "duration_per_axis": {"value": number(m[5]), "unit": "hr"}})
        m = re.fullmatch(rf"({N}) Grms @ ({N})\s*~\s*({N}) Hz, random, ({N}) hr/axis", text)
        if m:
            return result(kind, {"acceleration": {"value": number(m[1]), "unit": "Grms"}, "test_type": "random",
                                 "frequency": {"lower": number(m[2]), "upper": number(m[3]), "unit": "Hz"},
                                 "duration_per_axis": {"value": number(m[4]), "unit": "hr"}})
    # Retain useful explicit standards without claiming the entire statement was parsed.
    found = [m.group() for m in re.finditer(STANDARD, text)]
    if found:
        return result(kind, {"references": [{"standard": s} for s in found]}, "partially parsed",
                      "Test statement contains unsupported wording; read the complete source value.")
    return unsupported(kind, text)


def parse(attribute, raw):
    text = clean(raw).replace("−", "-")
    kind = attribute.kind
    if text.casefold() in MISSING:
        return result(kind, None, "missing")
    if kind in {"label", "identifier"}:
        return result(kind, text)
    if kind == "count":
        if re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)", text):
            return result(kind, int(text.replace(",", "")))
    elif kind == "boolean":
        if text.casefold() in {"yes", "no", "true", "false"}:
            return result(kind, text.casefold() in {"yes", "true"})
    elif kind == "quantity":
        parsed = parse_quantity(text, attribute.unit)
        if parsed:
            return result(kind, parsed)
    elif kind == "range":
        parsed = parse_range(text, attribute.unit)
        if parsed:
            return result(kind, parsed)
    elif kind == "dimensions":
        m = re.fullmatch(rf"({N})\s*[×x]\s*({N})\s*[×x]\s*({N})\s*(mm|cm)", text)
        if m and all(number(m[i]) > 0 for i in (1, 2, 3)):
            return result(kind, {"components": [number(m[i]) for i in (1, 2, 3)], "unit": m[4],
                                 "axes": None, "order": "source order"})
    elif kind == "form_factor":
        m = re.fullmatch(rf"(\d+)-pin (B2B|SO-DIMM) \(({N})\s*[×x]\s*({N})\s*(mm|cm)\)", text)
        if m:
            return result(kind, {"pin_count": int(m[1]), "connector": m[2],
                                 "footprint": {"components": [number(m[3]), number(m[4])],
                                               "unit": m[5], "axes": None}})
    elif kind == "certifications":
        entries = [x.strip() for x in text.split(",")]
        pattern = r"CE|FCC(?: Class [AB])?|UKCA|KC|REACH|RoHS|EN\s*\d+(?:-\d+)*|MIL-STD-\d+[A-Z]?"
        if all(entries):
            known = all(re.fullmatch(pattern, entry) for entry in entries)
            return result(kind, entries, "parsed" if known else "partially parsed",
                          None if known else "List includes an unrecognized certification label; entries preserved.")
    elif kind == "mounting":
        entries = [x.strip() for x in text.split(",")]
        if entries and all(x in {"Desktop", "DIN rail", "Wall mount", "VESA"} for x in entries):
            return result(kind, entries)
    elif kind == "slots":
        entries = [re.fullmatch(r"([BEM])-key(?: (\d{4}))?", x.strip()) for x in text.split(",")]
        if entries and all(entries):
            return result(kind, [{"key": m[1], "size_code": m[2]} for m in entries])
    elif kind == "cooling":
        if text == "Fan/Fanless":
            return result(kind, {"alternatives": ["Fan", "Fanless"], "installed_option": None})
        if text in {"Fanless", "Fan"}:
            return result(kind, {"label": text})
    elif kind == "conditions":
        entries = [x.strip() for x in text.split(",")]
        known = {"Depends on power mode", "Depends on installed peripherals", "Requires airflow"}
        if all(x in known for x in entries):
            return result(kind, entries)
        recognized = [x for x in entries if x in known]
        if recognized:
            return result(kind, recognized, "partially parsed", "Additional unsupported operating condition retained in raw text.")
    elif kind == "humidity":
        m = re.fullmatch(rf"({N})%\s*~\s*({N})%\s*,?\s*\(?non-condensing\)?", text)
        if m and 0 <= number(m[1]) <= number(m[2]) <= 100:
            return result(kind, {"humidity": {"lower": number(m[1]), "upper": number(m[2]), "unit": "%"},
                                 "condition": "non-condensing"})
        m = re.fullmatch(rf"({N})% @ ({N})\s*°C(?: \(({N})\s*°F\))? \(non-condensing\)", text)
        if m and 0 <= number(m[1]) <= 100:
            parsed = {"humidity": {"value": number(m[1]), "unit": "%", "bound": "unspecified"},
                      "temperature": {"value": number(m[2]), "unit": "°C"}, "condition": "non-condensing"}
            if m[3]:
                parsed["alternate_temperature"] = {"value": number(m[3]), "unit": "°F"}
                if abs(normalized(number(m[3]), "°F")["value"] - number(m[2])) > 0.6:
                    return result(kind, parsed, "partially parsed", "Celsius and Fahrenheit conditions disagree.")
            return result(kind, parsed)
    elif kind in {"shock", "vibration"}:
        return parse_test(text, kind)
    elif kind == "performance_basis":
        m = re.fullmatch(r"(INT\d+|FP\d+) (TOPS|TFLOPS) \((dense|sparse)(?:, (Base|Super))?\)", text)
        if m:
            return result(kind, {"precision": m[1], "metric": m[2], "sparsity": m[3], "mode": m[4]})
    return unsupported(kind, text)


def excel_value(record):
    """Typed scalar numbers with visible units; compound values retain source text."""
    if record["parse_status"] in {"missing", "conflict"}:
        return None, "General"
    if record["parse_status"] == "parsed":
        if record["kind"] == "count":
            return record["parsed"], "#,##0"
        if record["kind"] == "quantity":
            p = record["parsed"]
            precision = max(0, -Decimal(str(p["value"])).as_tuple().exponent)
            pattern = "#,##0" + ("." + "0" * precision if precision else "")
            return p["value"], pattern + '" ' + p["unit"] + '"'
    return record["raw"], "@"
