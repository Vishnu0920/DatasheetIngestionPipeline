/** Five-sheet workbook authoring through the public artifact-tool API. */
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { createHash } from 'node:crypto';

const modules = process.env.ARTIFACT_NODE_MODULES || path.join(os.homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'node', 'node_modules');
const requireArtifact = createRequire(path.join(path.dirname(modules), '_artifact_resolver.cjs'));
const { Workbook, SpreadsheetFile } = await import(pathToFileURL(requireArtifact.resolve('@oai/artifact-tool')).href);
const directory = path.resolve(process.argv[2]);
const schema = JSON.parse(await fs.readFile(path.join(directory, 'schema.json'), 'utf8'));
const records = JSON.parse(await fs.readFile(path.join(directory, 'records.json'), 'utf8'));
const workbook = Workbook.create();
const colors = ['#233B50', '#336B87'];
const literal = value => typeof value === 'string' && value.startsWith('=') ? "'" + value : value;

function width(column) {
  if (column.width) return column.width;
  if (column.name === 'Sources') return 64;
  if (column.name === 'Description') return 65;
  if (['Notes', 'Review Notes', 'Conditions', 'Reported Compatible Families'].includes(column.name)) return 48;
  if (column.name === 'Product ID') return 35;
  if (['Product Name', 'System Name', 'Module Name'].includes(column.name)) return 32;
  if (column.name === 'Compatibility Scope') return 29;
  if (['Product Category', 'Product Class'].includes(column.name)) return 25;
  if (['shock', 'vibration', 'conditions', 'humidity', 'slots', 'certifications'].includes(column.kind)) return 44;
  if (column.kind === 'count') return 17;
  return 24;
}

for (const definition of schema.sheets) {
  const sheet = workbook.worksheets.add(definition.name);
  const rows = records.tables[definition.name];
  const last = definition.columns.at(-1).excel_column;
  const endRow = rows.length + 2;
  sheet.showGridLines = false;
  sheet.tabColor = definition.name === 'Products' ? '#233B50' : '#336B87';
  sheet.getRange(`A1:${last}${endRow}`).format = {font: {name: 'Helvetica Neue', size: 10, color: '#172B3A'},
    verticalAlignment: 'center', horizontalAlignment: 'left', wrapText: true, rowHeight: 14};
  sheet.getRange(`A2:${last}2`).values = [definition.columns.map(c => c.name)];
  if (rows.length) {
    sheet.getRange(`A3:${last}${endRow}`).values = rows.map(row => row.cells.map(c => literal(c.value)));
    const table = sheet.tables.add(`A2:${last}${endRow}`, true, definition.name.replace(/[^A-Za-z0-9_]/g, '') + 'Table');
    table.style = 'TableStyleLight1';
    table.showFilterButton = true;
  }
  sheet.getRange(`A2:${last}2`).format = {fill: '#F2F2F2', font: {bold: true, color: '#233B50', size: 10},
    horizontalAlignment: 'center', verticalAlignment: 'center', wrapText: true, rowHeight: 44};
  for (const [i, group] of definition.groups.entries()) {
    const band = sheet.getRange(group.range);
    if (group.first_column !== group.last_column) band.merge();
    sheet.getRange(`${definition.columns[group.first_column - 1].excel_column}1`).values = [[group.spec_type]];
    band.format = {fill: colors[i % 2], font: {bold: true, color: '#FFFFFF', size: 10},
      horizontalAlignment: 'center', verticalAlignment: 'center', rowHeight: 23};
    const boundary = definition.columns[group.first_column - 1].excel_column;
    sheet.getRange(`${boundary}2:${boundary}${endRow}`).format.borders = {left: {style: 'thin', color: '#CCD7DF'}};
  }
  for (const column of definition.columns) {
    const letter = column.excel_column;
    sheet.getRange(`${letter}1:${letter}${endRow}`).format.columnWidth = width(column);
    for (const [i, row] of rows.entries()) {
      const source = row.cells[column.index - 1];
      const target = sheet.getRange(`${letter}${i + 3}`);
      target.setNumberFormat(source.number_format);
      if (typeof source.value === 'number') target.format.horizontalAlignment = 'right';
    }
  }
  if (rows.length) {
    sheet.getRange(`A3:${last}${endRow}`).format.autofitRows();
    const status = definition.columns.find(c => c.name === 'Extraction Status');
    if (status) sheet.getRange(`${status.excel_column}3:${status.excel_column}${endRow}`).conditionalFormats.addCustom(
      `=$${status.excel_column}3="Review required"`, {fill: '#FFF1D6', font: {color: '#8A4B08', bold: true}});
  }
  sheet.freezePanes.freezeRows(definition.freeze_rows);
  sheet.freezePanes.freezeColumns(definition.freeze_columns);
}
workbook.worksheets.setActiveWorksheet('Products');
workbook.recalculate();
const inspection = await workbook.inspect({kind: 'table', range: 'Products!A2:F5', include: 'values', tableMaxRows: 4, tableMaxCols: 6, maxChars: 1800});
await fs.writeFile(path.join(directory, 'workbook_inspection.txt'), inspection.ndjson);
await (await SpreadsheetFile.exportXlsx(workbook)).save(path.join(directory, 'products.xlsx'));

if (process.argv.includes('--previews')) {
  await fs.mkdir(path.join(directory, 'previews'), {recursive: true});
  for (const definition of schema.sheets) {
    const end = Math.max(...definition.groups.filter(g => g.first_column <= 6).map(g => g.last_column));
    const last = definition.columns[end - 1].excel_column;
    const row = Math.min(7, definition.row_count + 2);
    // The renderer can crop headers incorrectly on very wide tables. Use the
    // documented whole-sheet crop for those instead of a narrow subrange.
    const options = definition.column_count > 50
      ? {sheetName: definition.name, autoCrop: 'all', scale: 1, format: 'png'}
      : {sheetName: definition.name, range: `A1:${last}${row}`, scale: 1.5, format: 'png'};
    const image = await workbook.render(options);
    await fs.writeFile(path.join(directory, 'previews', definition.name.replace(/[^A-Za-z0-9]/g, '_') + '.png'), new Uint8Array(await image.arrayBuffer()));
  }
}
const packageInfo = JSON.parse(await fs.readFile(path.join(modules, '@oai', 'artifact-tool', 'package.json'), 'utf8'));
const digest = createHash('sha256').update(await fs.readFile(path.join(directory, 'products.xlsx'))).digest('hex');
await fs.writeFile(path.join(directory, '.export_complete.json'), JSON.stringify({sha256: digest, node_version: process.version, artifact_tool_version: packageInfo.version}));
console.log(JSON.stringify({workbook: 'products.xlsx', sheets: schema.sheets.map(s => ({name: s.name, rows: s.row_count}))}));
process.exit(0);
