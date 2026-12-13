"""CLI: PDFs -> typed records + frozen schema -> Excel -> independent verification."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4

from hierarchy import build_data
from xlsx_support import add_notes_and_defaults, verify_workbook

HERE = Path(__file__).resolve().parent
DEFAULT_INPUT = HERE / "datasheets"
DEFAULT_OUTPUT = HERE / "output"


def write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def publish_file(source, destination):
    """Copy bytes into the destination ACL, then atomically replace the filename.

    Windows tempfile directories are intentionally owner-only. Renaming their
    children into output keeps those restricted ACLs and prevents desktop apps
    running as the user from reading the files. A new ordinary file created in
    the destination directory inherits that directory's existing permissions.
    Do not use tempfile.mkstemp or copy2 here: those preserve restrictive metadata.
    """
    source, destination = Path(source), Path(destination)
    temporary = destination.with_name("." + destination.name + ".publish-" + uuid4().hex)
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            shutil.copyfileobj(reader, writer)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def resolve_runtime(node_arg=None, modules_arg=None):
    root = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node"
    modules = Path(modules_arg or os.environ.get("ARTIFACT_NODE_MODULES") or root / "node_modules").resolve()
    if not (modules / "@oai/artifact-tool/package.json").is_file():
        raise RuntimeError("@oai/artifact-tool not found. Set --node-modules or ARTIFACT_NODE_MODULES to the runtime node_modules folder.")
    node = node_arg or os.environ.get("ARTIFACT_NODE")
    if not node:
        bundled = modules.parent / "bin" / ("node.exe" if os.name == "nt" else "node")
        node = str(bundled) if bundled.is_file() else shutil.which("node")
    if not node:
        raise RuntimeError("Node.js not found. Supply --node with an absolute executable path.")
    return node, modules


def run(input_dir=DEFAULT_INPUT, output_dir=DEFAULT_OUTPUT, *, node=None, node_modules=None, extract_only=False, previews=False, mappings_dir=HERE / "inputs"):
    # Validate and extract before publishing any outputs. A failed export cannot
    # replace the previous workbook with fresh JSON from a different source run.
    schema, records, report = build_data(input_dir, mappings_dir)
    runtime = None if extract_only else resolve_runtime(node, node_modules)
    destination = Path(output_dir).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=destination) as staging:
        stage = Path(staging)
        write_json(stage / "schema.json", schema)
        write_json(stage / "records.json", records)
        if not extract_only:
            executable, modules = runtime
            env = {**os.environ, "ARTIFACT_NODE_MODULES": str(modules)}
            command = [str(executable), str(HERE / "export_workbook.mjs"), str(stage)]
            if previews:
                command.append("--previews")
            completed = subprocess.run(command, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if completed.returncode:
                # Windows native preview teardown can report STATUS_STACK_BUFFER_OVERRUN
                # after every awaited write completes. Accept only this specific case,
                # require the completion digest, and still compare every saved cell below.
                marker = stage / ".export_complete.json"
                known_preview_teardown = (os.name == "nt" and previews
                    and completed.returncode & 0xFFFFFFFF == 0xC0000409 and marker.is_file())
                if known_preview_teardown:
                    expected_hash = json.loads(marker.read_text(encoding="utf-8"))["sha256"]
                    known_preview_teardown = sha256((stage / "products.xlsx").read_bytes()).hexdigest() == expected_hash
                if not known_preview_teardown:
                    raise RuntimeError(f"Workbook export failed (exit {completed.returncode}):\n" + completed.stderr[-8000:] + completed.stdout[-2000:])
                report["preview_runtime_warning"] = "Windows renderer returned 0xC0000409 after completion; completed workbook digest and all saved values were independently verified."
            export_info = json.loads((stage / ".export_complete.json").read_text(encoding="utf-8"))
            report["export_runtime"] = {k: export_info[k] for k in ("node_version", "artifact_tool_version")}
            add_notes_and_defaults(stage / "products.xlsx", schema, records)
            report.update(verify_workbook(stage / "products.xlsx", schema, records))
        report["output_mode"] = "extraction only" if extract_only else "workbook and JSON"
        write_json(stage / "validation_report.json", report)
        filenames = ["schema.json", "records.json", "validation_report.json"]
        if not extract_only:
            filenames += ["products.xlsx"]
        elif (destination / "products.xlsx").exists():
            raise RuntimeError("Extraction-only output must use a folder without an existing products.xlsx, to avoid mixing runs.")
        # Each individual file is atomically replaced after all generation/checks pass.
        for filename in filenames:
            publish_file(stage / filename, destination / filename)
        if previews:
            preview_dir = destination / "previews"
            preview_dir.mkdir(exist_ok=True)
            if (stage / "previews").exists():
                for preview in (stage / "previews").iterdir():
                    publish_file(preview, preview_dir / preview.name)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="PDF folder (default: datasheets/ in this repository)")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output folder (default: output/ in this repository)")
    parser.add_argument("--node", help="Node.js executable override")
    parser.add_argument("--node-modules", help="Runtime node_modules folder containing @oai/artifact-tool")
    parser.add_argument("--extract-only", action="store_true", help="Write JSON only, without requiring Node.js; use a separate output folder")
    parser.add_argument("--mappings", type=Path, default=HERE / "inputs", help="Folder containing optional manual mapping CSV inputs")
    parser.add_argument("--previews", action="store_true", help="Render a preview of each sheet")
    args = parser.parse_args()
    try:
        report = run(args.input, args.output, node=args.node, node_modules=args.node_modules,
                     extract_only=args.extract_only, previews=args.previews, mappings_dir=args.mappings)
    except (ValueError, RuntimeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 1 if report["products_requiring_review"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
