"""PDF products, module-family membership, compatibility, and five table views."""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from pathlib import Path
import json

from catalog import ATTRIBUTES, VERSION, key
from parsing import clean
from pdf_extract import field, product_from_document, read_document, update_status

SOM = "SoM"
SYSTEM = "Kit / Edge AI System"
SHEETS = ("Products", "SoMs", "Kits & Edge Systems", "Family Membership", "System Compatibility")
BY_NAME = {a.name: a for a in ATTRIBUTES}
COMMON = {"Compute Platforms", "CPU Cores", "GPU Architecture", "GPU CUDA Cores", "Tensor Cores", "NVDLA Engines",
          "Memory", "Memory Type", "Memory Bandwidth (GB/s)", "Memory Bandwidth, Super mode (GB/s)",
          "Max AI Performance (TOPS)", "Max AI Performance, Super mode (TOPS)", "Max FP32 TFLOPS",
          "Max FP32 TFLOPS, Super mode", "Max FP4 AI Performance (TFLOPS)", "AI Performance Basis",
          "Power Envelope", "Power Envelope, Super mode"}
SOM_ONLY = {"Form Factor", "Module Max TTP Temperature", "Module Max Junction Temperature"}
SYSTEM_ONLY = {a.name for a in ATTRIBUTES} - COMMON - {"Compute Module Families", "Module Max TTP Temperature", "Module Max Junction Temperature"}
SCOPES = {"Family-level statement", "Exact module listed", "All family members confirmed"}


def ident(prefix, *parts):
    return prefix + "-" + sha256("|".join(key(p) for p in parts).encode()).hexdigest()[:12]


def attr(product, name):
    return next(a for a in product["attributes"] if a["attribute"] == name)


def present(product, name):
    r = attr(product, name)
    return r["raw"] if r["parse_status"] == "parsed" else None


def sources_for(product, *names):
    return unique_sources([s for name in names for s in attr(product, name)["sources"]])


def unique_sources(sources):
    seen, out = set(), []
    for source in sources:
        token = json.dumps(source, sort_keys=True, ensure_ascii=True)
        if token not in seen:
            seen.add(token)
            out.append(source)
    return out


def pdf_names(sources):
    return sorted({s["pdf"] for s in sources if s.get("pdf")})


def source_text(sources):
    """One visible provenance value, with deduplicated pages beside each PDF."""
    grouped = defaultdict(lambda: {"pages": set(), "references": set()})
    for source in sources:
        if not source.get("pdf"):
            continue
        group = grouped[source["pdf"]]
        if source.get("page"):
            group["pages"].add(int(source["page"]))
        if source.get("page_reference"):
            group["references"].add(source["page_reference"])
    refs = []
    for pdf, group in sorted(grouped.items()):
        locations = []
        if group["pages"]:
            pages = sorted(group["pages"])
            locations.append(("p. " if len(pages) == 1 else "pp. ") + ", ".join(map(str, pages)))
        locations += sorted(group["references"])
        refs.append(f"{pdf} ({'; '.join(locations) or 'page not supplied'})")
    if any(s.get("origin") == "manual_csv" and not s.get("pdf") for s in sources):
        refs.append("Manual mapping (no PDF provided)")
    return "; ".join(refs) or "Manual mapping (no PDF provided)"


def product_sources(product):
    return unique_sources([s for value in product["fields"].values() for s in value["sources"]]
        + [s for value in product["attributes"] for s in value["sources"]]
        + [o["source"] for o in product["unknown_attributes"]])


def mapping_notes(record):
    # A removed status column must not turn rejected/conflicting evidence into
    # an apparently positive assertion. Keep those exceptions in ordinary notes.
    notes = list(record["notes"])
    if record["mapping_status"] in {"Rejected", "Conflict", "Manual unconfirmed"}:
        notes.insert(0, record["mapping_status"])
    return "; ".join(notes) or None


def classify(product):
    category = product["fields"]["Product Category"]
    token = key(category["value"] or "")
    cls = SOM if token == "systemonmodule" else SYSTEM if token in {"boardkit", "developerkit", "edgeaisystems"} else "Unknown"
    product["product_class"] = cls
    product["fields"]["Product Class"] = field(cls, "Exact Product Category classification", category["sources"], "generated",
                                                   rule_id="identity.category_to_class.v2")
    if cls == "Unknown":
        product["issues"].append("Unrecognized Product Category; no class detail sheet selected")
    allowed = COMMON | SOM_ONLY | {"Compute Module Families"} if cls == SOM else COMMON | SYSTEM_ONLY | {"Compute Module Families"}
    for record in product["attributes"]:
        if record["sources"] and record["attribute"] not in allowed and cls != "Unknown":
            product["issues"].append("Attribute outside approved class placement: " + record["attribute"])
    update_status(product)


def read_manual_csv(folder, filename, allowed):
    path = Path(folder) / filename
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or set(reader.fieldnames) - allowed:
            raise ValueError(f"Unexpected CSV headers in {path.name}: {reader.fieldnames}")
        result = []
        for line, row in enumerate(reader, 2):
            if None in row:
                raise ValueError(f"Extra CSV cells in {path.name}, row {line}; quote values containing commas")
            row = {k: clean(v) for k, v in row.items()}
            if any(row.values()):
                result.append((path.name, line, row))
        return result


def manual_sources(filename, line, row):
    evidence = {"origin": "manual_csv", "file": filename, "row": line, "raw_mapping": row}
    pdfs = [Path(x.strip()).name for x in row.get("source_pdf", "").split(";") if x.strip()]
    sources = [{**evidence, "pdf": name} for name in pdfs] or [evidence]
    if row.get("source_pages"):
        for source in sources:
            source["page_reference"] = row["source_pages"]
    return sources


def manual_status(row, *, membership=False):
    token = key(row.get("confirmation_status", ""))
    if token in {"", "confirmed", "manuallyconfirmed"}:
        return "Manually confirmed"
    if token in {"unconfirmed", "manualunconfirmed", "pending"}:
        return "Manual unconfirmed"
    if not membership and token in {"rejected", "notsupported"}:
        return "Rejected"
    raise ValueError("Unsupported confirmation_status: " + row.get("confirmation_status", ""))


class Relationships:
    def __init__(self, products):
        self.products = {p["product_id"]: p for p in products}
        self.families, self.members, self.compatibility = {}, {}, {}
        self.catalogue = {}
        for p in products:
            if p["product_class"] == SOM:
                pair = (key(present(p, "Compute Platforms") or ""), key(p["fields"]["Product Name"]["value"] or ""))
                if pair in self.catalogue:
                    raise ValueError("Ambiguous module identity: " + str(pair))
                self.catalogue[pair] = p

    def family(self, platform, name, sources):
        if not platform or not name or any(delimiter in name for delimiter in (",", ";")):
            raise ValueError("A mapping requires one explicit platform and one family name")
        family_id = ident("family", platform, name)
        existing = self.families.setdefault(family_id, {"family_id": family_id, "family_name": name,
                                                       "compute_platform": platform, "sources": []})
        existing["sources"] = unique_sources(existing["sources"] + sources)
        return family_id

    def member(self, platform, name, family_id, sources, catalogue_id=None, status="Source stated", notes=None, manual=False):
        if not name:
            raise ValueError("A module reference requires a nonempty module name")
        catalogue = self.catalogue.get((key(platform), key(name)))
        if catalogue_id:
            catalogue = self.products.get(catalogue_id)
            if not catalogue or catalogue["product_class"] != SOM:
                raise ValueError("Product ID must identify a SoM: " + catalogue_id)
            if key(catalogue["fields"]["Product Name"]["value"]) != key(name) or key(present(catalogue, "Compute Platforms") or "") != key(platform):
                raise ValueError("Manual module name/platform does not match Product ID")
        if catalogue:
            catalogue_id = catalogue["product_id"]
            name = catalogue["fields"]["Product Name"]["value"]
        module_id = ident("module", platform, name)
        record = self.members.get(module_id)
        if record:
            if record["family_id"] != family_id:
                if manual:
                    record.setdefault("prior_evidence", []).append({"family_id": record["family_id"], "sources": record["sources"]})
                    record["sources"] = []
                    record["family_id"] = family_id
                    record["notes"].append("Manual family override; original PDF assignment retained in prior_evidence")
                else:
                    record["family_candidates"] = sorted(set(record.get("family_candidates", []) + [family_id] + ([record["family_id"]] if record["family_id"] else [])))
                    record["family_id"] = None
                    status = "Conflict"
                    record["notes"].append("Conflicting source family assignments; no family selected")
            record["sources"] = unique_sources(record["sources"] + sources)
            record["mapping_status"] = status if manual or status == "Conflict" else record["mapping_status"]
            record["catalogue_product_id"] = catalogue_id or record["catalogue_product_id"]
        else:
            record = {"module_ref_id": module_id, "module_name": name, "compute_platform": platform,
                      "family_id": family_id, "catalogue_product_id": catalogue_id, "mapping_status": status,
                      "sources": unique_sources(sources), "notes": []}
            self.members[module_id] = record
        if notes:
            record["notes"].append(notes)
        record["notes"] = list(dict.fromkeys(record["notes"]))
        return module_id

    def compatible(self, product, family_id, scope, module_id, sources, status="Source stated", conditions=None, notes=None, manual=False):
        if product["product_class"] != SYSTEM:
            raise ValueError("Compatibility Product ID must identify a kit/system")
        if scope not in SCOPES:
            raise ValueError("Unsupported compatibility scope: " + scope)
        if (scope == "Exact module listed") != bool(module_id):
            raise ValueError("Only exact-module compatibility rows must specify a module")
        if scope == "All family members confirmed" and status != "Manually confirmed":
            raise ValueError("All-family compatibility requires explicit manual confirmation")
        record_id = ident("compat", product["product_id"], family_id, scope, module_id or "")
        record = self.compatibility.setdefault(record_id, {"compatibility_id": record_id, "system_product_id": product["product_id"],
            "family_id": family_id, "scope": scope, "module_ref_id": module_id,
            "mapping_status": status, "conditions": [], "sources": [], "notes": []})
        record["sources"] = unique_sources(record["sources"] + sources)
        if manual:
            record["mapping_status"] = status
        if conditions:
            record["conditions"].append(conditions)
        if notes:
            record["notes"].append(notes)
        for name in ("conditions", "notes"):
            record[name] = list(dict.fromkeys(record[name]))
        return record_id

    def seed(self):
        # Establish module membership from SoM PDFs before handling system references.
        ordered = sorted(self.products.values(), key=lambda p: (p["product_class"] != SOM, p["product_id"]))
        for product in ordered:
            platform, family_name = present(product, "Compute Platforms"), present(product, "Compute Module Families")
            if not family_name:
                continue
            try:
                family_id = self.family(platform, family_name, sources_for(product, "Compute Module Families"))
                if product["product_class"] == SOM:
                    self.member(platform, product["fields"]["Product Name"]["value"], family_id,
                                sources_for(product, "Compute Module Families"), product["product_id"])
                elif product["product_class"] == SYSTEM:
                    self.compatible(product, family_id, "Family-level statement", None,
                                    sources_for(product, "Compute Module Families"),
                                    notes="Source names this family; coverage of every module variant is not inferred")
                    module_name = present(product, "Compute Modules")
                    if module_name:
                        if any(delimiter in module_name for delimiter in (",", ";")):
                            raise ValueError("Multiple module names need separate explicit manual mapping rows")
                        evidence = sources_for(product, "Compute Modules", "Compute Module Families")
                        module_id = self.member(platform, module_name, family_id, evidence,
                                                notes="Module/family associated because this source explicitly lists one of each")
                        self.compatible(product, family_id, "Exact module listed", module_id, evidence,
                                        notes="Listed under Compatibility; this does not establish an installed or included module")
            except ValueError as exc:
                product["issues"].append(str(exc))
                update_status(product)

    def apply_manual(self, folder):
        membership = read_manual_csv(folder, "family_membership.csv", {"module_name", "compute_platform", "family_name",
            "product_id", "confirmation_status", "source_pdf", "source_pages", "notes"})
        compatibility = read_manual_csv(folder, "system_compatibility.csv", {"product_id", "compute_platform", "family_name",
            "scope", "module_name", "confirmation_status", "source_pdf", "source_pages", "conditions", "notes"})
        seen_members, seen_compat = {}, {}
        for filename, line, row in membership:
            for name in ("module_name", "compute_platform", "family_name"):
                if not row.get(name):
                    raise ValueError(f"{filename}, row {line}: missing {name}")
            signature = (key(row["compute_platform"]), key(row["module_name"]))
            definition = (key(row["family_name"]), manual_status(row, membership=True))
            if signature in seen_members and seen_members[signature] != definition:
                raise ValueError(f"Conflicting manual membership rows for {row['module_name']}")
            seen_members[signature] = definition
            evidence = manual_sources(filename, line, row)
            family_id = self.family(row["compute_platform"], row["family_name"], evidence)
            self.member(row["compute_platform"], row["module_name"], family_id, evidence,
                        row.get("product_id") or None, manual_status(row, membership=True), row.get("notes"), True)
        scope_aliases = {"family": "Family-level statement", "familylevelstatement": "Family-level statement",
                         "module": "Exact module listed", "exactmodulelisted": "Exact module listed",
                         "allfamilymembersconfirmed": "All family members confirmed"}
        for filename, line, row in compatibility:
            for name in ("product_id", "compute_platform", "family_name", "scope"):
                if not row.get(name):
                    raise ValueError(f"{filename}, row {line}: missing {name}")
            product = self.products.get(row["product_id"])
            if not product or product["product_class"] != SYSTEM:
                raise ValueError(f"{filename}, row {line}: unknown kit/system Product ID")
            scope = scope_aliases.get(key(row["scope"]))
            if not scope:
                raise ValueError(f"{filename}, row {line}: invalid scope")
            evidence = manual_sources(filename, line, row)
            family_id = self.family(row["compute_platform"], row["family_name"], evidence)
            module_id = None
            if scope == "Exact module listed":
                if not row.get("module_name"):
                    raise ValueError(f"{filename}, row {line}: exact-module scope requires module_name")
                module_id = ident("module", row["compute_platform"], row["module_name"])
                known = self.members.get(module_id)
                if known and known["family_id"] != family_id:
                    raise ValueError("Module family mismatch; correct family_membership.csv first")
                if not known:
                    if manual_status(row) == "Rejected":
                        raise ValueError("A rejected compatibility row cannot establish module membership; add family_membership.csv first")
                    module_id = self.member(row["compute_platform"], row["module_name"], family_id, evidence,
                                            status=manual_status(row), notes="Referenced by manual exact-module compatibility")
            elif row.get("module_name"):
                raise ValueError(f"{filename}, row {line}: module_name is only valid with module scope")
            signature = (product["product_id"], family_id, scope, module_id)
            status = manual_status(row)
            if signature in seen_compat and seen_compat[signature] != status:
                raise ValueError("Conflicting manual compatibility statuses")
            seen_compat[signature] = status
            self.compatible(product, family_id, scope, module_id, evidence, status, row.get("conditions"), row.get("notes"), True)
        return {"membership_rows": len(membership), "compatibility_rows": len(compatibility)}


def column(name, group, *, key_name=None, kind="text", description="", attribute=None, width=None):
    result = {"name": name, "key": key_name or name, "spec_type": group, "kind": kind, "description": description}
    if attribute:
        result.update(attribute.export())
        result["name"] = name
        result["key"] = attribute.id
        result["source_attribute"] = attribute.name
    if width:
        result["width"] = width
    return result


def attribute_column(attribute, name=None):
    return column(name or attribute.name, attribute.spec_type, attribute=attribute, kind=attribute.kind, description=attribute.description)


def cell(value, note=None, number_format=None):
    return {"value": value, "number_format": number_format or ("#,##0" if isinstance(value, int) else "@"), "note": note}


def evidence_note(sources):
    lines = []
    for source in sources:
        location = ", ".join(f"{name}: {source[name]}" for name in ("pdf", "page", "table", "row", "file", "origin") if source.get(name) is not None)
        lines.append(location)
        if source.get("raw_text"):
            lines.append("Original: " + source["raw_text"])
        if source.get("page_reference"):
            lines.append("Manual page reference: " + source["page_reference"])
    return "\n".join(lines)


def field_cell(product, name):
    r = product["fields"][name]
    note = f"Field: {name}\nMethod: {r['method']}\nSource PDF: {product['fields']['Source PDF']['value']}"
    if r["sources"]:
        note += "\n" + evidence_note(r["sources"])
    return cell(r["value"], note if r["value"] is not None or r["sources"] else None)


def attribute_cell(product, name):
    r = attr(product, name)
    note = f"Spec Type: {r['spec_type']}\nAttribute: {r['attribute']}\nRule: {r['rule_id']}\nStatus: {r['parse_status']}\n" + evidence_note(r["sources"])
    fmt = r["excel_number_format"]
    return cell(r["excel_value"], note if r["sources"] else None, fmt)


def derived_cell(value, description, sources):
    return cell(value, description + ("\n" + evidence_note(sources) if sources else ""))


def excel_letter(number):
    text = ""
    while number:
        number, rem = divmod(number - 1, 26)
        text = chr(65 + rem) + text
    return text


def sheet_definition(name, columns, rows, row_key):
    groups = []
    for i, c in enumerate(columns, 1):
        c.update(index=i, excel_column=excel_letter(i))
        if groups and groups[-1]["spec_type"] == c["spec_type"]:
            groups[-1]["last_column"] = i
        else:
            groups.append({"spec_type": c["spec_type"], "first_column": i, "last_column": i})
    for group in groups:
        group["range"] = f"{excel_letter(group['first_column'])}1:{excel_letter(group['last_column'])}1"
    return {"name": name, "columns": columns, "groups": groups, "row_count": len(rows), "column_count": len(columns),
            "spec_type_header_row": 1, "attribute_header_row": 2, "first_data_row": 3, "freeze_rows": 2,
            "freeze_columns": 2, "row_key": row_key, "source_column": next(c["excel_column"] for c in columns if c["name"] == "Sources")}


def make_tables(products, relationships):
    prefix_names = ["Product ID", "Product Name", "Product Category", "Product Class", "Manufacturer", "Sources"]
    def prefix():
        return [column(n, "Source" if n == "Sources" else "Identity", description="Supporting PDF filenames and page numbers" if n == "Sources" else "Canonical product identity") for n in prefix_names]
    def base_row(product, extra_sources=()):
        sources = unique_sources(product_sources(product) + list(extra_sources))
        return [field_cell(product, n) if n != "Sources" else cell(source_text(sources), evidence_note(sources)) for n in prefix_names]
    definitions, tables = [], {}
    common_attrs = [a for a in ATTRIBUTES if a.name in COMMON]
    product_columns = prefix() + [column(n, "Identity") for n in ("Product Line", "Lifecycle Status")] + [attribute_column(a) for a in common_attrs]
    audit = ["Description", "Page Count", "Extraction Status", "Review Notes"]
    product_columns += [column(n, "Source & Extraction", kind="count" if n == "Page Count" else "text") for n in audit]
    product_rows = [{"row_key": p["product_id"], "product_id": p["product_id"],
                     "cells": base_row(p) + [field_cell(p, n) for n in ("Product Line", "Lifecycle Status")]
                       + [attribute_cell(p, a.name) for a in common_attrs] + [field_cell(p, n) for n in audit]} for p in products]
    definitions.append(sheet_definition("Products", product_columns, product_rows, "product_id")); tables["Products"] = product_rows

    som_columns = prefix() + [column("Module Family", "Family Membership")]
    som_attrs = [a for a in ATTRIBUTES if a.name in SOM_ONLY]
    som_columns += [attribute_column(a, "Module Form Factor" if a.name == "Form Factor" else None) for a in som_attrs] + [column("Review Notes", "Source & Extraction")]
    som_rows = []
    for p in products:
        if p["product_class"] != SOM:
            continue
        member = next((m for m in relationships.members.values() if m["catalogue_product_id"] == p["product_id"]), None)
        family = relationships.families.get(member["family_id"], {}) if member else {}
        sources = member["sources"] if member else []
        values = [family.get("family_name")]
        som_rows.append({"row_key": p["product_id"], "product_id": p["product_id"], "cells": base_row(p, sources)
                         + [derived_cell(v, "Derived from Family Membership, not independently edited", sources) for v in values]
                         + [attribute_cell(p, a.name) for a in som_attrs] + [field_cell(p, "Review Notes")]})
    definitions.append(sheet_definition("SoMs", som_columns, som_rows, "product_id")); tables["SoMs"] = som_rows

    kit_columns = prefix() + [column("Reported Compatible Families", "Compatibility")]
    kit_attrs = [a for a in ATTRIBUTES if a.name in SYSTEM_ONLY]
    kit_columns += [attribute_column(a, "Reported Form Factor" if a.name == "Form Factor" else "Reported Modules" if a.name == "Compute Modules" else None) for a in kit_attrs]
    kit_columns.append(column("Review Notes", "Source & Extraction"))
    kit_rows = []
    for p in products:
        if p["product_class"] != SYSTEM:
            continue
        relations = [r for r in relationships.compatibility.values() if r["system_product_id"] == p["product_id"] and r["mapping_status"] not in {"Rejected", "Conflict"}]
        family_ids = sorted({r["family_id"] for r in relations})
        families = sorted({relationships.families[f]["family_name"] for f in family_ids})
        sources = unique_sources([s for r in relations for s in r["sources"]])
        p["reported_compatible_families"] = families
        summary = ["; ".join(families) or None]
        kit_rows.append({"row_key": p["product_id"], "product_id": p["product_id"], "cells": base_row(p, sources)
                        + [derived_cell(v, "Summary of non-rejected explicit System Compatibility rows; no family-to-module expansion", sources) for v in summary]
                        + [attribute_cell(p, a.name) for a in kit_attrs] + [field_cell(p, "Review Notes")]})
    definitions.append(sheet_definition("Kits & Edge Systems", kit_columns, kit_rows, "product_id")); tables["Kits & Edge Systems"] = kit_rows

    membership_names = [("Product ID", "Module"), ("Module Name", "Module"), ("Sources", "Source"),
        ("Module Family", "Family Membership"), ("Compute Platform", "Family Membership"), ("Notes", "Mapping")]
    membership_columns = [column(n, g) for n, g in membership_names]
    membership_rows = []
    for member in sorted(relationships.members.values(), key=lambda m: (m["compute_platform"], m["module_name"])):
        family = relationships.families.get(member["family_id"], {})
        notes = mapping_notes(member)
        if not member["catalogue_product_id"]:
            notes = "Referenced only; no ingested product datasheet" + ("; " + notes if notes else "")
        values = [member["catalogue_product_id"], member["module_name"], source_text(member["sources"]), family.get("family_name"),
            member["compute_platform"], notes]
        note = "Module-family membership evidence\n" + evidence_note(member["sources"])
        membership_rows.append({"row_key": [member["compute_platform"], member["module_name"]], "product_id": member["catalogue_product_id"],
                                "cells": [cell(v, note if v is not None else None) for v in values]})
    definitions.append(sheet_definition("Family Membership", membership_columns, membership_rows, ["Compute Platform", "Module Name"])); tables["Family Membership"] = membership_rows

    compatibility_names = [("Product ID", "System"), ("System Name", "System"), ("Sources", "Source"),
        ("Module Family", "Compatibility"), ("Compute Platform", "Compatibility"),
        ("Compatibility Scope", "Compatibility"), ("Module Name", "Compatibility"),
        ("Conditions", "Mapping"), ("Notes", "Mapping")]
    compatibility_columns = [column(n, g) for n, g in compatibility_names]
    compatibility_rows = []
    for r in sorted(relationships.compatibility.values(), key=lambda r: (r["system_product_id"], r["family_id"], r["scope"], r["module_ref_id"] or "")):
        p, family = relationships.products[r["system_product_id"]], relationships.families[r["family_id"]]
        member = relationships.members.get(r["module_ref_id"], {})
        values = [p["product_id"], p["fields"]["Product Name"]["value"], source_text(r["sources"]),
            family["family_name"], family["compute_platform"], r["scope"], member.get("module_name"),
            "; ".join(r["conditions"]) or None, mapping_notes(r)]
        note = "Explicit compatibility statement; membership does not imply compatibility or installed hardware\n" + evidence_note(r["sources"])
        compatibility_rows.append({"row_key": [p["product_id"], family["compute_platform"], family["family_name"], r["scope"], member.get("module_name")],
                                   "product_id": p["product_id"], "cells": [cell(v, note if v is not None else None) for v in values]})
    definitions.append(sheet_definition("System Compatibility", compatibility_columns, compatibility_rows,
        ["Product ID", "Compute Platform", "Module Family", "Compatibility Scope", "Module Name"])); tables["System Compatibility"] = compatibility_rows
    return definitions, tables


def public_relationships(relationships):
    """Publish natural names and the one catalogue Product ID, never join hashes."""
    def family_value(family_id):
        f = relationships.families.get(family_id, {})
        return {"family_name": f.get("family_name"), "compute_platform": f.get("compute_platform")}
    families = [{k: v for k, v in f.items() if k != "family_id"}
                for f in sorted(relationships.families.values(), key=lambda f: (f["compute_platform"], f["family_name"]))]
    members = []
    for m in sorted(relationships.members.values(), key=lambda m: (m["compute_platform"], m["module_name"])):
        item = {k: v for k, v in m.items() if k not in {"module_ref_id", "family_id", "catalogue_product_id", "family_candidates", "prior_evidence"}}
        item.update(product_id=m["catalogue_product_id"], family_name=family_value(m["family_id"])["family_name"])
        if "family_candidates" in m:
            item["family_candidates"] = [family_value(f) for f in m["family_candidates"]]
        if "prior_evidence" in m:
            item["prior_evidence"] = [{**family_value(prior["family_id"]), "sources": prior["sources"]} for prior in m["prior_evidence"]]
        members.append(item)
    compatibility = []
    for r in relationships.compatibility.values():
        item = {k: v for k, v in r.items() if k not in {"compatibility_id", "system_product_id", "family_id", "module_ref_id"}}
        p = relationships.products[r["system_product_id"]]
        item.update(product_id=p["product_id"], system_name=p["fields"]["Product Name"]["value"],
                    module_name=relationships.members.get(r["module_ref_id"], {}).get("module_name"), **family_value(r["family_id"]))
        compatibility.append(item)
    compatibility.sort(key=lambda r: (r["product_id"], r["compute_platform"], r["family_name"], r["scope"], r["module_name"] or ""))
    return families, members, compatibility


def build_data(input_dir, mappings_dir=None):
    folder = Path(input_dir)
    if not folder.is_dir():
        raise ValueError("Input folder does not exist: " + str(folder))
    paths = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"), key=lambda p: (p.name.casefold(), p.name))
    if not paths:
        raise ValueError("No PDF files found in " + str(folder))
    documents = [read_document(p) for p in paths]
    products = [product_from_document(d) for d in documents]
    duplicate_ids = Counter(p["product_id"] for p in products)
    for product, document in zip(products, documents):
        if duplicate_ids[product["product_id"]] > 1:
            suffix = sha256(document["pdf"].encode()).hexdigest()[:10]
            product["product_id"] += "-" + suffix
            product["fields"]["Product ID"]["value"] = product["product_id"]
            product["issues"].append("Duplicate product identity; rows retained with source-specific IDs")
        classify(product)
    relationships = Relationships(products)
    relationships.seed()
    manual_counts = relationships.apply_manual(mappings_dir) if mappings_dir is not None else {"membership_rows": 0, "compatibility_rows": 0}
    for relation in relationships.compatibility.values():
        if relation["module_ref_id"] and relation["mapping_status"] != "Rejected":
            member = relationships.members[relation["module_ref_id"]]
            if member["family_id"] != relation["family_id"]:
                relation["prior_mapping_status"] = relation["mapping_status"]
                relation["mapping_status"] = "Conflict"
                relation["notes"].append("Exact-module relationship conflicts with current family membership; review the relationship explicitly")
                product = relationships.products[relation["system_product_id"]]
                product["issues"].append("Exact-module compatibility conflicts with current family membership")
                update_status(product)
    for member in relationships.members.values():
        if member["mapping_status"] == "Conflict" and member["catalogue_product_id"]:
            product = relationships.products[member["catalogue_product_id"]]
            product["issues"].append("Conflicting module-family membership")
            update_status(product)
    definitions, tables = make_tables(products, relationships)
    schema = {"pipeline_version": VERSION, "layout_version": "product-hierarchy-v2.1", "sheets": definitions,
              "class_rules": {"System-on-Module": SOM, "Board Kit": SYSTEM, "Developer Kit": SYSTEM, "edge ai systems": SYSTEM},
              "row_source_policy": "One Sources column on every sheet combines supporting PDF filenames and page numbers. Manual-only evidence or missing page references are explicitly labeled.",
              "identity_policy": "Product ID is the only exported ID type. Detail and relationship sheets reuse the main Products ID; families and uncatalogued modules use natural names.",
              "mapping_policy": "Module membership and explicit compatibility are independent. Family-level statements never expand into inferred module compatibility.",
              "technical_attributes": [a.export() for a in ATTRIBUTES]}
    families, memberships, compatibility = public_relationships(relationships)
    records = {"pipeline_version": VERSION, "products": products, "source_documents": documents,
               "module_families": families, "family_memberships": memberships,
               "system_compatibility": compatibility, "tables": tables}
    missing_sources = []
    for definition in definitions:
        col = next(c["index"] - 1 for c in definition["columns"] if c["name"] == "Sources")
        missing_sources.extend((definition["name"], row["row_key"]) for row in tables[definition["name"]] if not row["cells"][col]["value"])
    if missing_sources:
        raise ValueError("Output rows missing visible provenance: " + str(missing_sources))
    report = {"pipeline_version": VERSION, "input_pdfs": len(documents), "input_pages": sum(d["page_count"] for d in documents),
        "extracted_table_rows": sum(len(d["observations"]) for d in documents), "products": len(products),
        "product_classes": dict(Counter(p["product_class"] for p in products)), "module_families": len(relationships.families),
        "module_references": len(relationships.members), "reference_only_modules": sum(not m["catalogue_product_id"] for m in relationships.members.values()),
        "compatibility_statements": len(relationships.compatibility), "compatibility_scope_counts": dict(Counter(r["scope"] for r in relationships.compatibility.values())),
        "manual_mapping_inputs": manual_counts, "category_defaults": sum(p["fields"]["Product Category"]["status"] == "defaulted" for p in products),
        "observed_attribute_parse_statuses": dict(Counter(r["parse_status"] for p in products for r in p["attributes"] if r["sources"])),
        "products_requiring_review": sum(bool(p["issues"]) for p in products),
        "mapping_conflicts": sum(m["mapping_status"] == "Conflict" for m in relationships.members.values()) + sum(r["mapping_status"] == "Conflict" for r in relationships.compatibility.values()),
        "rows_with_visible_source": sum(len(rows) for rows in tables.values()),
        "sheets": {s["name"]: {"rows": s["row_count"], "columns": s["column_count"]} for s in definitions},
        "issues": [{"pdf": p["fields"]["Source PDF"]["value"], "issues": p["issues"]} for p in products if p["issues"]], "workbook_verified": False}
    return schema, records, report
