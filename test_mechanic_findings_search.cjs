const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync(`${__dirname}/static/mechanic_findings.html`, 'utf8');
for (const match of html.matchAll(/<script>([\s\S]*?)<\/script>/g)) new Function(match[1]);
const start = html.indexOf('const normalize=');
const end = html.indexOf('const date=', start);
assert(start > 0 && end > start);
const context = vm.createContext({});
vm.runInContext(html.slice(start, end), context);
const rows = [
  {id: 1, registration: 'PH22NFO', technician_id: 5, technician_name: 'CATALIN', status: 'sent', original_text: 'PH22NFO CONSTATARE: termostat', resends: [{customer_message: 'Modul ABS defect'}]},
  {id: 2, registration: 'B-123 ABC', technician_id: 6, technician_name: 'Ștefan', status: 'pending_review', finding_text: 'Plăcuțe uzate'},
  {id: 3, appointment_id: 10, technician_id: 5, technician_name: 'CATALIN', status: 'needs_review', original_text: 'Alt mesaj'}
];
const cars = [{id: 10, registration: 'CJ99XYZ', job_number: 'APP-33'}];
const search = (query, history = false) => Array.from(context.visibleFindings(rows, cars, history, query), row => row.id);

// Reproduce the photo: the sent NFO finding must be found from the pending tab.
assert.deepEqual(search('NFO'), [1]);
assert.deepEqual(search('nfo', true), [1]);
assert.deepEqual(search('PH 22-NFO'), [1]);
assert.deepEqual(search('catalin'), [1, 3]);
assert.deepEqual(search('stefan'), [2]);
assert.deepEqual(search('placute'), [2]);
assert.deepEqual(search('ABS'), [1]);
assert.deepEqual(search('XYZ', true), [3]);
assert.deepEqual(search('APP 33'), [3]);
assert.deepEqual(search('NONEXISTENT'), []);
// Clearing the search restores the selected list.
assert.deepEqual(search(''), [2, 3]);
assert.deepEqual(search('', true), [1]);
assert.equal(context.findingAuthor(rows[0]), 'CATALIN');
assert.equal(context.findingAuthor({technician_id: 77}), 'Tehnician neidentificat (ID 77)');
assert(html.includes("el('strong',`Constatat de: ${findingAuthor(row)}`"));
assert(html.includes("const rows=visibleFindings(data.rows,data.appointments,history,$('search').value)"));
console.log('OK: partial plate search across both lists, authors, message text, accents and cleared search');

// Run the actual page script and its input handler against the photo's state.
class Element {
  constructor() { this.children = []; this.value = ''; this._text = ''; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(' '); }
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  replaceChildren(...nodes) { this._text = ''; this.children = nodes; }
  setAttribute() {}
  addEventListener() {}
}
const elements = new Map();
const get = id => { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); };
const page = vm.createContext({
  document: {getElementById: get, querySelectorAll: () => [], createElement: () => new Element(), createElementNS: () => new Element()},
  setInterval: () => {},
  fetch: async (url, options) => {
    assert.equal(url, '/api/dashboard/mechanic-findings');
    assert.equal(options?.method, undefined);
    return {ok: true, json: async () => ({rows: [rows[0]], appointments: []})};
  }
});
const main = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].find(m => m[1].includes('function render()'))[1];
vm.runInContext(main, page);
setImmediate(() => {
  try {
    assert(get('rows').textContent.includes('Nu sunt constatări în așteptare'));
    get('search').value = 'NFO';
    get('search').oninput();
    assert(get('rows').textContent.includes('PH22NFO'));
    assert(get('rows').textContent.includes('Constatat de: CATALIN'));
    assert(get('rows').textContent.includes('Tehnician: CATALIN'));
    assert(get('status').textContent.includes('1 din 1'));
    assert(get('listDescription').textContent.includes('întregul istoric'));
    get('search').value = '';
    get('search').oninput();
    assert(get('rows').textContent.includes('Nu sunt constatări în așteptare'));
    get('history').onclick();
    assert(get('rows').textContent.includes('Constatat de: CATALIN'));
    console.log('OK: actual page input finds sent NFO from pending list and renders author');
  } catch (error) { console.error(error); process.exitCode = 1; }
});
