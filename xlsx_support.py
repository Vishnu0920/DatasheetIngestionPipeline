"""Standard OOXML source notes, workbook defaults, and independent saved-file checks.

The workbook itself is authored by artifact-tool. These helpers only add legacy
Excel Notes (the public exporter has no documented note-creation operation) and
set standard package metadata. No Excel-writing Python package is used.
"""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import math
import posixpath
import xml.etree.ElementTree as ET


S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
C = "http://schemas.openxmlformats.org/package/2006/content-types"
V = "urn:schemas-microsoft-com:vml"
X = "urn:schemas-microsoft-com:office:excel"
O = "urn:schemas-microsoft-com:office:office"
ET.register_namespace("", S)
ET.register_namespace("r", R)


def xml(data):
    return ET.tostring(data, encoding="utf-8", xml_declaration=True)


def workbook_parts(parts):
    root = ET.fromstring(parts["xl/workbook.xml"])
    relationships = ET.fromstring(parts["xl/_rels/workbook.xml.rels"])
    targets = {rel.get("Id"): rel.get("Target") for rel in relationships}
    result = {}
    for sheet in root.find(f"{{{S}}}sheets"):
        target = targets[sheet.get(f"{{{R}}}id")]
        target = target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/" + target)
        result[sheet.get("name")] = target
    return result


def make_note(row, column):
    return row["cells"][column["index"] - 1].get("note")


def add_notes_and_defaults(path, schema, records):
    path = Path(path)
    with ZipFile(path) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    sheets = workbook_parts(parts)
    content_types = ET.fromstring(parts["[Content_Types].xml"])
    if not any(x.get("Extension") == "vml" for x in content_types):
        ET.SubElement(content_types, f"{{{C}}}Default", Extension="vml", ContentType="application/vnd.openxmlformats-officedocument.vmlDrawing")
    for sheet_no, definition in enumerate(schema["sheets"], 1):
        notes = []
        for row, product in enumerate(records["tables"][definition["name"]], 3):
            for column in definition["columns"]:
                note = make_note(product, column)
                if note:
                    notes.append((column["excel_column"] + str(row), row - 1, column["index"] - 1, note))
        comment_root = ET.Element(f"{{{S}}}comments")
        ET.SubElement(ET.SubElement(comment_root, f"{{{S}}}authors"), f"{{{S}}}author").text = "Ingestion pipeline"
        comment_list = ET.SubElement(comment_root, f"{{{S}}}commentList")
        vml = ET.Element("xml")
        shape_type = ET.SubElement(vml, f"{{{V}}}shapetype", id="_x0000_t202", coordsize="21600,21600",
                                  attrib={f"{{{O}}}spt": "202", "path": "m,l,21600r21600,l21600,xe"})
        ET.SubElement(shape_type, f"{{{V}}}stroke", joinstyle="miter")
        ET.SubElement(shape_type, f"{{{V}}}path", attrib={"gradientshapeok": "t", f"{{{O}}}connecttype": "rect"})
        for n, (address, row, col, note) in enumerate(notes, 1):
            element = ET.SubElement(comment_list, f"{{{S}}}comment", ref=address, authorId="0")
            ET.SubElement(ET.SubElement(element, f"{{{S}}}text"), f"{{{S}}}t").text = note
            shape = ET.SubElement(vml, f"{{{V}}}shape", id=f"_x0000_s{1024+n}", type="#_x0000_t202",
                                  style="position:absolute;width:360pt;height:150pt;visibility:hidden", fillcolor="#ffffe1",
                                  attrib={f"{{{O}}}insetmode": "auto"})
            ET.SubElement(shape, f"{{{V}}}fill", color2="#ffffe1")
            ET.SubElement(shape, f"{{{V}}}shadow", on="t", color="black", obscured="t")
            ET.SubElement(shape, f"{{{V}}}path", attrib={f"{{{O}}}connecttype": "none"})
            ET.SubElement(ET.SubElement(shape, f"{{{V}}}textbox", style="mso-direction-alt:auto"), "div", style="text-align:left")
            client = ET.SubElement(shape, f"{{{X}}}ClientData", ObjectType="Note")
            ET.SubElement(client, f"{{{X}}}MoveWithCells")
            ET.SubElement(client, f"{{{X}}}SizeWithCells")
            ET.SubElement(client, f"{{{X}}}AutoFill").text = "False"
            ET.SubElement(client, f"{{{X}}}Row").text = str(row)
            ET.SubElement(client, f"{{{X}}}Column").text = str(col)
        comment_part = f"xl/comments/ingestion{sheet_no}.xml"
        vml_part = f"xl/drawings/ingestionNotes{sheet_no}.vml"
        parts[comment_part], parts[vml_part] = xml(comment_root), xml(vml)
        ET.SubElement(content_types, f"{{{C}}}Override", PartName="/" + comment_part,
                      ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml")
        sheet_part = sheets[definition["name"]]
        relation_part = posixpath.dirname(sheet_part) + "/_rels/" + posixpath.basename(sheet_part) + ".rels"
        rels = ET.fromstring(parts[relation_part]) if relation_part in parts else ET.Element(f"{{{P}}}Relationships")
        for rel_id, rel_type, target in [("rIdIngestionComments", "comments", "../comments/ingestion" + str(sheet_no) + ".xml"),
                                         ("rIdIngestionNotes", "vmlDrawing", "../drawings/ingestionNotes" + str(sheet_no) + ".vml")]:
            if any(r.get("Id") == rel_id for r in rels):
                raise ValueError("Unexpected duplicate note relationship")
            ET.SubElement(rels, f"{{{P}}}Relationship", Id=rel_id, Type=R + "/" + rel_type, Target=target)
        parts[relation_part] = xml(rels)
        sheet = ET.fromstring(parts[sheet_part])
        # legacyDrawing follows drawing and precedes these optional later elements.
        legacy = ET.Element(f"{{{S}}}legacyDrawing", {f"{{{R}}}id": "rIdIngestionNotes"})
        after_legacy = {"legacyDrawingHF", "picture", "oleObjects", "controls", "webPublishItems", "tableParts", "extLst"}
        insertion = next((i for i, child in enumerate(sheet) if child.tag.split("}")[-1] in after_legacy), len(sheet))
        sheet.insert(insertion, legacy)
        view = sheet.find(f"{{{S}}}sheetViews/{{{S}}}sheetView")
        if view is not None:
            pane = view.find(f"{{{S}}}pane")
            if pane is None:
                pane = ET.Element(f"{{{S}}}pane")
                view.insert(0, pane)
            pane.attrib.update(xSplit=str(definition["freeze_columns"]), ySplit="2", topLeftCell="C3", activePane="bottomRight", state="frozen")
        # The exporter can estimate shorter heights for empty rows. Keep table bodies readable.
        for row in sheet.findall(f"{{{S}}}sheetData/{{{S}}}row"):
            if int(row.get("r")) >= 3 and float(row.get("ht", "14")) < 14:
                row.set("ht", "14")
                row.set("customHeight", "1")
        # Consistent support-sheet print defaults without scaling wide data to
        # unreadable one-page output. Insert in the required OOXML element order.
        order = ["pageMargins", "pageSetup", "headerFooter", "rowBreaks", "colBreaks", "customProperties",
                 "cellWatches", "ignoredErrors", "smartTags", "drawing", "legacyDrawing", "legacyDrawingHF",
                 "picture", "oleObjects", "controls", "webPublishItems", "tableParts", "extLst"]
        for name, attributes in [("pageMargins", {"left": "0.25", "right": "0.25", "top": "0.25", "bottom": "0.25", "header": "0.3", "footer": "0.3"}),
                                 ("pageSetup", {"orientation": "landscape"})]:
            element = sheet.find(f"{{{S}}}{name}")
            if element is None:
                element = ET.Element(f"{{{S}}}{name}")
                later = set(order[order.index(name) + 1:])
                index = next((i for i, c in enumerate(sheet) if c.tag.split("}")[-1] in later), len(sheet))
                sheet.insert(index, element)
            element.attrib.update(attributes)
        parts[sheet_part] = xml(sheet)
    book = ET.fromstring(parts["xl/workbook.xml"])
    calc = book.find(f"{{{S}}}calcPr")
    if calc is None:
        calc = ET.SubElement(book, f"{{{S}}}calcPr")
    calc.attrib.update(calcMode="autoNoTable", iterate="1", iterateCount="100", iterateDelta="0.001")
    # Set the Normal style and theme as well as the explicitly formatted cells.
    styles = ET.fromstring(parts["xl/styles.xml"])
    normal = next(x for x in styles.find(f"{{{S}}}cellStyles") if x.get("name") == "Normal" or x.get("builtinId") == "0")
    base = styles.find(f"{{{S}}}cellStyleXfs")[int(normal.get("xfId"))]
    font = styles.find(f"{{{S}}}fonts")[int(base.get("fontId", "0"))]
    font_name = font.find(f"{{{S}}}name")
    if font_name is None:
        font_name = ET.SubElement(font, f"{{{S}}}name")
    font_name.set("val", "Helvetica Neue")
    for cell_style in styles.find(f"{{{S}}}cellXfs"):
        alignment = cell_style.find(f"{{{S}}}alignment")
        if alignment is None:
            alignment = ET.Element(f"{{{S}}}alignment")
            position = next((i for i, child in enumerate(cell_style) if child.tag.split("}")[-1] in {"protection", "extLst"}), len(cell_style))
            cell_style.insert(position, alignment)
        alignment.set("vertical", "center")
    parts["xl/styles.xml"] = xml(styles)
    if "xl/theme/theme1.xml" in parts:
        theme = ET.fromstring(parts["xl/theme/theme1.xml"])
        drawing_ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
        for role in ("majorFont", "minorFont"):
            latin = theme.find(f".//{{{drawing_ns}}}{role}/{{{drawing_ns}}}latin")
            if latin is not None:
                latin.set("typeface", "Helvetica Neue")
        parts["xl/theme/theme1.xml"] = xml(theme)
    parts["xl/workbook.xml"] = xml(book)
    parts["[Content_Types].xml"] = xml(content_types)
    temporary = path.with_suffix(".notes.tmp")
    with ZipFile(temporary, "w", ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    temporary.replace(path)


def read_cells(parts, sheet_part):
    strings = []
    if "xl/sharedStrings.xml" in parts:
        strings = ["".join(x.itertext()) for x in ET.fromstring(parts["xl/sharedStrings.xml"])]
    sheet = ET.fromstring(parts[sheet_part])
    cells = {}
    for cell in sheet.findall(f"{{{S}}}sheetData/{{{S}}}row/{{{S}}}c"):
        typ = cell.get("t")
        val = cell.find(f"{{{S}}}v")
        if cell.find(f"{{{S}}}f") is not None:
            raise ValueError("Unexpected formula in source-value workbook: " + cell.get("r"))
        if typ == "s":
            value = strings[int(val.text)] if val is not None else None
        elif typ == "inlineStr":
            value = "".join(cell.find(f"{{{S}}}is").itertext())
        elif typ in {"str", "e"}:
            if typ == "e":
                raise ValueError("Excel error: " + (val.text if val is not None else ""))
            value = val.text if val is not None else None
        elif typ == "b":
            value = bool(int(val.text))
        elif val is not None and val.text is not None:
            value = float(val.text)
            if value.is_integer():
                value = int(value)
        else:
            value = None
        cells[cell.get("r")] = value
    return sheet, cells


def verify_workbook(path, schema, records):
    with ZipFile(path) as archive:
        if archive.testzip():
            raise ValueError("Workbook ZIP checksum failed")
        parts = {name: archive.read(name) for name in archive.namelist()}
    sheet_parts = workbook_parts(parts)
    if list(sheet_parts) != [s["name"] for s in schema["sheets"]]:
        raise ValueError("Workbook does not contain exactly the expected sheets in order")
    checked = 0
    for definition in schema["sheets"]:
        sheet, cells = read_cells(parts, sheet_parts[definition["name"]])
        expected_merges = {g["range"] for g in definition["groups"] if g["last_column"] > g["first_column"]}
        merges = {m.get("ref") for m in sheet.findall(f"{{{S}}}mergeCells/{{{S}}}mergeCell")}
        if merges != expected_merges:
            raise ValueError("Spec Type merge ranges differ from schema: " + definition["name"])
        for group in definition["groups"]:
            if cells.get(group["range"].split(":")[0]) != group["spec_type"]:
                raise ValueError("Incorrect Spec Type header")
        pane = sheet.find(f"{{{S}}}sheetViews/{{{S}}}sheetView/{{{S}}}pane")
        if pane is None or pane.get("topLeftCell") != "C3" or pane.get("xSplit") != str(definition["freeze_columns"]) or pane.get("ySplit") != "2":
            raise ValueError("Frozen headers/product columns are missing")
        notes = ET.fromstring(parts[f"xl/comments/ingestion{schema['sheets'].index(definition)+1}.xml"])
        note_addresses = {c.get("ref") for c in notes.findall(f"{{{S}}}commentList/{{{S}}}comment")}
        for column in definition["columns"]:
            if cells.get(column["excel_column"] + "2") != column["name"]:
                raise ValueError("Incorrect attribute header")
            for row, product in enumerate(records["tables"][definition["name"]], 3):
                address = column["excel_column"] + str(row)
                expected = product["cells"][column["index"] - 1]["value"]
                actual = cells.get(address)
                if isinstance(expected, (float, int)) and not isinstance(expected, bool):
                    equal = isinstance(actual, (float, int)) and math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-12)
                else:
                    equal = actual == expected
                if not equal:
                    raise ValueError(f"Saved value mismatch at {definition['name']}!{address}: {actual!r} != {expected!r}")
                if make_note(product, column) and address not in note_addresses:
                    raise ValueError("Source note missing: " + address)
                checked += 1
    return {"workbook_verified": True, "cells_compared": checked, "sheet_headers_merges_notes_and_freezes_verified": True}
