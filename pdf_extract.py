"""Read source PDFs and build the versioned, provenance-preserving data model."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import re

import pdfplumber

from catalog import (ALIASES, ATTRIBUTES, DEFAULT_CATEGORY, IDENTITY, LOOKUP,
                     MANUFACTURERS, key, slug)
from parsing import MISSING, clean, excel_value, parse


def read_document(path):
    document = {"pdf": path.name, "sha256": sha256(path.read_bytes()).hexdigest(),
                "page_count": 0, "metadata_title": "", "heading": "", "description": "",
                "observations": [], "issues": []}
    try:
        with pdfplumber.open(path) as pdf:
            document["page_count"] = len(pdf.pages)
            document["metadata_title"] = str(pdf.metadata.get("Title") or "")
            for page_no, page in enumerate(pdf.pages, 1):
                recognized = 0
                tables = page.find_tables()
                if page_no == 1:
                    # Use geometry to exclude table cells from the introductory region.
                    bottom = min((t.bbox[1] for t in tables), default=page.height)
                    intro = page.crop((0, 0, page.width, bottom)).extract_text() or ""
                    lines = [clean(x) for x in intro.splitlines() if clean(x)]
                    stop = next((i for i, line in enumerate(lines) if key(line) == "specifications"), len(lines))
                    lines = lines[:stop]
                    if lines:
                        document["heading"] = lines[0]
                        document["description"] = " ".join(lines[1:])
                for table_no, table in enumerate(tables, 1):
                    rows = table.extract()
                    if not rows:
                        continue
                    headers = [key(cell) for cell in rows[0]]
                    expected = ("spectype", "attribute", "value")
                    if not all(headers.count(h) == 1 for h in expected):
                        continue
                    recognized += 1
                    indices = [headers.index(h) for h in expected]
                    for row_no, row in enumerate(rows[1:], 2):
                        if len(row) <= max(indices):
                            document["issues"].append(f"Page {page_no}, table {table_no}, row {row_no}: short row")
                            continue
                        cells = [row[i] or "" for i in indices]
                        spec, name, value = [clean(x) for x in cells]
                        if (key(spec), key(name), key(value)) == expected:
                            continue
                        source = {"pdf": path.name, "page": page_no, "table": table_no, "row": row_no}
                        observation = {"raw_spec_type": cells[0], "raw_attribute": cells[1],
                                       "raw_text": cells[2], "spec_type": spec, "attribute": name,
                                       "value": value, "source": source}
                        document["observations"].append(observation)
                        if not spec or not name:
                            document["issues"].append(f"Page {page_no}, table {table_no}, row {row_no}: missing label")
                if not recognized:
                    document["issues"].append(f"Page {page_no}: no recognized Spec type / Attribute / Value table")
    except Exception as exc:
        document["issues"].append(f"PDF read failed: {type(exc).__name__}: {exc}")
    if not document["observations"]:
        document["issues"].append("No specification rows extracted")
    return document


def source_evidence(observation):
    return {**observation["source"], "raw_spec_type": observation["raw_spec_type"],
            "raw_attribute": observation["raw_attribute"], "raw_text": observation["raw_text"]}


def combine(attribute, observations):
    present = [o for o in observations if o["value"].casefold() not in MISSING]
    distinct = list(dict.fromkeys(o["value"] for o in present))
    record = {"attribute_id": attribute.id, "spec_type": attribute.spec_type, "attribute": attribute.name,
              "rule_id": "parse." + attribute.kind + ".v1", "raw": present[0]["value"] if present else None,
              "raw_text": present[0]["raw_text"] if present else None,
              "sources": [source_evidence(o) for o in observations]}
    if len(distinct) > 1:
        record.update(kind=attribute.kind, parsed=None, parse_status="conflict", raw=None,
                      warnings=["Conflicting source values; no value selected."], candidates=distinct)
    else:
        record.update(parse(attribute, record["raw"] or ""))
    record["excel_value"], record["excel_number_format"] = excel_value(record)
    return record


def field(value=None, method="Not specified", sources=None, status=None, **extra):
    return {"value": value, "method": method, "sources": sources or [],
            "status": status or ("extracted" if value is not None else "missing"), **extra}


def identity_field(document, label, issues):
    rows = [r for r in document["observations"] if key(r["spec_type"]) == "identity"
            and key(r["attribute"]) == key(label)]
    values = list(dict.fromkeys(r["value"] for r in rows if r["value"].casefold() not in MISSING))
    if len(values) > 1:
        issues.append(f"Conflicting Identity / {label}: " + " | ".join(values))
        return field(method="Specification table", sources=[source_evidence(r) for r in rows],
                     status="conflict", candidates=values)
    if values:
        return field(values[0], "Specification table", [source_evidence(r) for r in rows])
    return field(sources=[source_evidence(r) for r in rows])


def vendor_prefix(text, separator=" "):
    for name in sorted(MANUFACTURERS, key=len, reverse=True):
        prefix = name if separator == " " else name.replace(" ", separator)
        if re.match(re.escape(prefix) + r"(?:\b|_)", text, re.IGNORECASE):
            return name
    return None


def product_from_document(document):
    issues = list(document["issues"])
    pdf = document["pdf"]
    manufacturer = identity_field(document, "Manufacturer", issues)
    title = clean(document["metadata_title"])
    title_vendor = vendor_prefix(title)
    if manufacturer["status"] != "conflict":
        if manufacturer["value"]:
            if title_vendor and key(title_vendor) != key(manufacturer["value"]):
                issues.append("Manufacturer identity row conflicts with PDF title metadata")
        elif title_vendor:
            manufacturer = field(title_vendor, "PDF title metadata", [{"pdf": pdf, "metadata_key": "Title", "raw_text": document["metadata_title"]}])
        elif vendor := vendor_prefix(Path(pdf).stem, "_"):
            manufacturer = field(vendor, "Filename prefix (review)", [{"pdf": pdf, "origin": "filename"}])
            issues.append("Manufacturer obtained from filename fallback; verify it")
    if not manufacturer["value"]:
        issues.append("Missing or conflicting manufacturer")

    heading = document["heading"]
    if heading and key(heading) not in {"datasheet", "specifications", "datasheets"}:
        name = field(heading, "Page 1 heading", [{"pdf": pdf, "page": 1, "region": "above specification table"}])
    elif title:
        fallback = re.sub(r"\s+datasheet(?:\s*\(sample\))?$", "", title, flags=re.IGNORECASE)
        if title_vendor:
            fallback = fallback[len(title_vendor):].strip()
        name = field(fallback or None, "PDF title metadata", [{"pdf": pdf, "metadata_key": "Title"}])
    else:
        name = field()
    if not name["value"]:
        issues.append("Missing product name")

    category = identity_field(document, "Device Type", issues)
    if category["status"] != "conflict" and not category["value"]:
        if not document["issues"]:
            category = field(DEFAULT_CATEGORY, "User-defined default", category["sources"], "defaulted",
                             rule_id="identity.missing_device_type.default.v1")
        else:
            issues.append("Category default withheld because PDF extraction is incomplete")
    product_line = identity_field(document, "Product Line", issues)
    lifecycle = identity_field(document, "Lifecycle Status", issues)
    product_id = slug((manufacturer["value"] or "unknown") + " " + (name["value"] or Path(pdf).stem))
    fields = {
        "Product ID": field(product_id, "Manufacturer/name slug", status="generated"),
        "Product Name": name, "Product Category": category, "Manufacturer": manufacturer,
        "Product Line": product_line, "Lifecycle Status": lifecycle,
        "Description": field(document["description"] or None, "Page 1 introduction",
                             [{"pdf": pdf, "page": 1, "region": "between heading and Specifications"}]),
        "Source PDF": field(pdf, "Input filename"), "Page Count": field(document["page_count"], "PDF structure"),
        "Manufacturer Source": field(manufacturer["method"], "Extraction method", status="generated"),
        "Product Category Source": field(category["method"], "Extraction method", status="generated"),
    }
    indexed = defaultdict(list)
    unknown = []
    for observation in document["observations"]:
        pair = (key(observation["spec_type"]), key(observation["attribute"]))
        if pair[0] == "identity" and pair[1] in IDENTITY:
            continue
        attr = LOOKUP.get(ALIASES.get(pair, pair))
        if attr:
            indexed[attr.id].append(observation)
        else:
            unknown.append(observation)
            issues.append("Unknown attribute retained in records.json: " + observation["spec_type"] + " / " + observation["attribute"])
    attributes = [combine(a, indexed[a.id]) for a in ATTRIBUTES]
    for record in attributes:
        if record["parse_status"] not in {"parsed", "missing"}:
            issues.append(record["attribute"] + ": " + record["parse_status"])
    product = {"product_id": product_id, "fields": fields, "attributes": attributes,
               "unknown_attributes": unknown, "issues": list(dict.fromkeys(issues))}
    update_status(product)
    return product


def update_status(product):
    issues = list(dict.fromkeys(product["issues"]))
    product["issues"] = issues
    product["fields"]["Extraction Status"] = field("Review required" if issues else "OK", "Validation", status="generated")
    product["fields"]["Review Notes"] = field("; ".join(issues) or None, "Validation", status="generated")
