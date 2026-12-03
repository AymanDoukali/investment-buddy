// Small helpers for every page: the menu on narrow screens, numeric columns, sortable and filterable tables.
// Nothing here changes a value: it only reorders, hides or aligns what the server rendered.
(() => {
  const nav = document.querySelector('nav.side');
  const toggle = nav && nav.querySelector('.nav-toggle');
  const closeMenu = () => { nav.classList.remove('open'); toggle.setAttribute('aria-expanded', 'false'); };
  if (toggle) {
    toggle.addEventListener('click', () => toggle.setAttribute('aria-expanded', String(nav.classList.toggle('open'))));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && nav.classList.contains('open')) { closeMenu(); toggle.focus(); }
    });
  }

  // Light / dark: the choice is kept in this browser. The charts redraw on the `themechange` event.
  const themeButton = document.querySelector('.theme-toggle');
  const showTheme = () => { themeButton.textContent = tr(document.documentElement.dataset.theme === 'dark' ? 'Light mode' : 'Dark mode'); };
  if (themeButton) {
    showTheme();
    themeButton.addEventListener('click', () => {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      localStorage.setItem('theme', next);
      showTheme();
      document.dispatchEvent(new CustomEvent('themechange'));
    });
  }

  // Language: the server renders the page in the language of the cookie, so a change is a cookie and a reload.
  const langButton = document.querySelector('.lang-toggle');
  if (langButton) {
    langButton.addEventListener('click', () => {
      const d = langButton.dataset;
      document.cookie = `${d.cookie}=${d.to}; path=/; max-age=${d.days * 86400}; SameSite=Lax`;
      location.reload();
    });
  }

  const numeric = /^(n\/a|[+\-−]?\d[\d.,\s]*(\s?%)?)$/;  // \s: the narrow space that groups the thousands in French
  const text = (cell) => (cell.dataset.v !== undefined ? cell.dataset.v : cell.textContent).trim();
  const fr = document.documentElement.lang === 'fr';  // 3 501,70 in French, 3,501.70 in English (formats.py)
  const value = (t) => parseFloat((fr ? t.replace(/\s/g, '').replace(',', '.') : t.replace(/,/g, '')).replace('−', '-').replace(/[^\d.+\-]/g, ''));

  // A column whose every filled cell is a number (or n/a) is right-aligned; a sortable table gets a button in each header.
  const enhance = (root) => {
    root.querySelectorAll('table').forEach((table) => {
      const head = table.tHead && table.tHead.rows[0];
      if (!head) return;
      const width = head.cells.length;
      const rows = [...table.tBodies].flatMap((b) => [...b.rows]).filter((r) => r.cells.length === width);
      const foot = table.tFoot ? [...table.tFoot.rows].filter((r) => r.cells.length === width) : [];
      if (table.classList.contains('stack')) rows.forEach((r) => [...r.cells].forEach((c, i) => { c.dataset.label = head.cells[i].textContent.trim(); }));  // a row becomes a card on a phone (style.css)
      [...head.cells].forEach((th, i) => {
        const filled = rows.map((r) => text(r.cells[i])).filter(Boolean);
        const isNumber = filled.length > 0 && filled.every((v) => numeric.test(v));
        th.dataset.type = isNumber ? 'num' : 'text';
        if (isNumber) [th, ...rows.map((r) => r.cells[i]), ...foot.map((r) => r.cells[i])].forEach((c) => c.classList.add('num'));
        if (table.classList.contains('sortable') && th.textContent.trim() && !th.querySelector('.th-btn')) {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'th-btn';
          button.append(...th.childNodes);
          th.append(button);
        }
      });
    });
  };

  // Sorting and filtering. A table class="sortable" is entirely in the page: sorted and filtered here. A table of a paged form (Screening, ETFs, Orders) is sorted and
  // filtered by the server on the whole table: the form carries the sort ("column:asc,column:desc"), the filters (JSON) and `extend`, set by a shift-click.
  // A click on a header sorts by it (again: reverses it), Shift+click adds it as the next criterion. The Sort and Filters panels do the same with a list.
  const mk = (tag, text = '', props = {}) => Object.assign(document.createElement(tag), { textContent: text, ...props });
  const tableOf = (key) => document.querySelector(`[data-colset="${key}"] table`);
  const numberOps = ['>=', '<=', '='];

  const sortRows = (table) => {
    const head = table.tHead.rows[0], body = table.tBodies[0], sorts = table._sorts || [];
    if (!table._original) table._original = [...body.rows];
    [...head.cells].forEach((th) => { th.removeAttribute('aria-sort'); const b = th.querySelector('.th-btn'); if (b) b.removeAttribute('data-n'); });
    sorts.forEach((s, i) => {
      const th = head.cells[s.col];
      th.setAttribute('aria-sort', s.asc ? 'ascending' : 'descending');
      if (sorts.length > 1) th.querySelector('.th-btn').dataset.n = i + 1;
    });
    const rows = (sorts.length ? [...body.rows] : table._original).filter((r) => r.cells.length === head.cells.length);
    const key = (row, s) => { const t = text(row.cells[s.col]); return head.cells[s.col].dataset.type === 'num' ? value(t) : t.toLowerCase(); };
    rows.sort((a, b) => {
      for (const s of sorts) {
        const x = key(a, s), y = key(b, s);
        if (head.cells[s.col].dataset.type === 'num') {  // n/a goes last whichever the direction
          if (Number.isNaN(x) || Number.isNaN(y)) { if (Number.isNaN(x) !== Number.isNaN(y)) return Number.isNaN(x) - Number.isNaN(y); continue; }
          if (x !== y) return s.asc ? x - y : y - x;
        } else {
          const c = x.localeCompare(y);
          if (c) return s.asc ? c : -c;
        }
      }
      return 0;
    });
    body.append(...rows);
  };

  const rowPasses = (row, f) => {
    const t = text(row.cells[f.col]);
    if (f.op === 'contains') return t.toLowerCase().includes(f.value.toLowerCase());
    if (f.op === 'is') return t.toLowerCase() === f.value.toLowerCase();
    const n = value(t), w = Number(f.value);
    if (Number.isNaN(n)) return false;  // a missing figure fails a numeric filter
    return f.op === '>=' ? n >= w : f.op === '<=' ? n <= w : Math.abs(n - w) <= 1e-9 * Math.max(1, Math.abs(w));
  };

  const showRows = (table) => {
    const field = document.querySelector(`[data-filter="#${table.id}"]`);
    const q = field ? field.value.trim().toLowerCase() : '', filters = table._filters || [];
    const rows = [...table.tBodies[0].rows];
    let shown = 0;
    rows.forEach((r) => { r.hidden = (Boolean(q) && !r.textContent.toLowerCase().includes(q)) || filters.some((f) => !rowPasses(r, f)); if (!r.hidden) shown++; });
    const count = field && document.querySelector(field.dataset.count);
    if (count) count.textContent = q || filters.length ? shown + ' ' + tr('of') + ' ' + rows.length : rows.length + ' ' + tr('rows');
  };

  document.addEventListener('click', (e) => {
    const button = e.target.closest('.th-btn');
    if (!button) return;
    const th = button.closest('th'), table = th.closest('table'), col = th.cellIndex, now = table._sorts || [];
    table._sorts = e.shiftKey
      ? (now.some((s) => s.col === col) ? now.map((s) => (s.col === col ? { ...s, asc: !s.asc } : s)) : [...now, { col, asc: true }])
      : [{ col, asc: now.length && now[0].col === col ? !now[0].asc : true }];
    sortRows(table);
    showTools(table);
  });

  document.addEventListener('click', (e) => {  // a shift-click on a header of a paged table asks the server for one more criterion
    const b = e.target.closest('.sort-btn');
    if (b && b.form && b.form.elements.extend) b.form.elements.extend.value = e.shiftKey ? '1' : '';
  }, true);

  document.addEventListener('input', (e) => {
    const field = e.target.closest('[data-filter]');
    if (field) showRows(document.querySelector(field.dataset.filter));
  });

  // What the Sort and Filters panels work on: the table of a key, its sortable columns, and the sort and the filters in force (the same shape in both kinds of table).
  const tools = (key) => {
    const table = tableOf(key);
    if (!table || !table.tHead) return null;
    const client = table.classList.contains('sortable'), form = client ? null : table.closest('form');
    if (!client && !form) return null;
    const heads = [...table.tHead.rows[0].cells].map((th) => {
      const b = th.querySelector('.sort-btn, .th-btn');
      return b && { col: String(client ? th.cellIndex : b.value), label: th.textContent.trim(), num: th.dataset.type === 'num', scale: Number(th.dataset.scale || 1), noFilter: th.hasAttribute('data-nofilter') };
    }).filter(Boolean);
    const scale = (col) => (heads.find((h) => h.col === col) || { scale: 1 }).scale;
    const clean = (n) => String(Number(n.toPrecision(12)));
    return {
      table, heads,
      getSorts: () => (client
        ? (table._sorts || []).map((s) => ({ col: String(s.col), asc: s.asc }))
        : form.elements.sorts.value.split(',').filter(Boolean).map((p) => ({ col: p.slice(0, p.lastIndexOf(':')), asc: p.endsWith(':asc') }))),
      setSorts: (list) => {
        if (client) { table._sorts = list.map((s) => ({ col: Number(s.col), asc: s.asc })); sortRows(table); showTools(table); return; }
        form.elements.sorts.value = list.map((s) => s.col + ':' + (s.asc ? 'asc' : 'desc')).join(',');
        form.requestSubmit();
      },
      getFilters: () => (client
        ? (table._filters || []).map((f) => ({ col: String(f.col), op: f.op, value: f.value }))
        : JSON.parse(form.elements.filters.value || '[]').map(([col, op, v]) => ({ col, op, value: numberOps.includes(op) ? clean(Number(v) / scale(col)) : v }))),
      setFilters: (list) => {
        if (client) { table._filters = list.map((f) => ({ ...f, col: Number(f.col) })); showRows(table); showTools(table); return; }
        form.elements.filters.value = JSON.stringify(list.map((f) => [f.col, f.op, numberOps.includes(f.op) ? clean(Number(f.value) * scale(f.col)) : f.value]));
        form.requestSubmit();
      },
    };
  };

  // The buttons say how many sort criteria and filters are in force, and a line names them (with a button to clear the filters): nothing is hidden silently.
  const showTools = (table) => {
    const holder = table.closest('[data-colset]');
    const key = holder && holder.dataset.colset, t = key && tools(key);
    if (!t) return;
    const sorts = t.getSorts(), filters = t.getFilters(), label = (c) => (t.heads.find((h) => h.col === c) || { label: c }).label;
    const sortButton = document.querySelector(`[data-sortbutton="${key}"]`), filterButton = document.querySelector(`[data-filterbutton="${key}"]`);
    if (sortButton) sortButton.textContent = tr('Sort') + (sorts.length ? ' · ' + sorts.length : '');
    if (filterButton) filterButton.textContent = tr('Filters') + (filters.length ? ' · ' + filters.length : '');
    const state = document.querySelector(`[data-toolstate="${key}"]`);
    if (!state) return;
    const parts = [];
    if (sorts.length) parts.push(tr('Sorted by') + ' ' + sorts.map((s) => label(s.col) + (s.asc ? ' ↑' : ' ↓')).join(', '));
    if (filters.length) parts.push(tr('Filtered:') + ' ' + filters.map((f) => label(f.col) + ' ' + ({ contains: tr('contains'), is: tr('is'), '>=': '≥', '<=': '≤' }[f.op] || f.op) + ' ' + f.value).join(' ; '));
    state.replaceChildren(mk('span', parts.join(' · ')));
    if (filters.length) {
      const clear = mk('button', tr('Clear the filters'), { type: 'button', className: 'linklike' });
      clear.onclick = () => t.setFilters([]);
      state.append(' ', clear);
    }
  };
  const showAllTools = (root) => root.querySelectorAll('[data-colset]').forEach((h) => { const t = h.querySelector('table'); if (t) showTools(t); });

  const sortPanel = (panel) => {
    const t = tools(panel.dataset.sortpick);
    if (!t) return;
    const now = t.getSorts(), rows = [];
    const body = mk('div', '', { className: 'colpop-body single' });
    for (let i = 0; i < 3; i++) {
      const col = mk('select', '', { ariaLabel: tr(i ? 'Then by' : 'Sort by') }), way = mk('select', '', { ariaLabel: tr('Direction') });
      col.append(mk('option', '—', { value: '' }), ...t.heads.map((h) => mk('option', h.label, { value: h.col })));
      way.append(mk('option', tr('Ascending'), { value: 'asc' }), mk('option', tr('Descending'), { value: 'desc' }));
      if (now[i]) { col.value = now[i].col; way.value = now[i].asc ? 'asc' : 'desc'; }
      const row = mk('div', '', { className: 'colpop-row' });
      row.append(mk('span', tr(i ? 'Then by' : 'Sort by')), col, way);
      body.append(row);
      rows.push([col, way]);
    }
    const apply = mk('button', tr('Apply'), { type: 'button' }), clear = mk('button', tr('Clear'), { type: 'button', className: 'secondary' });
    const close = mk('button', tr('Close'), { type: 'button', className: 'secondary' });
    apply.onclick = () => {
      const list = [];
      rows.forEach(([c, w]) => { if (c.value && !list.some((s) => s.col === c.value)) list.push({ col: c.value, asc: w.value === 'asc' }); });
      panel.hidePopover(); t.setSorts(list);
    };
    clear.onclick = () => { panel.hidePopover(); t.setSorts([]); };
    close.onclick = () => panel.hidePopover();
    const bar = mk('div', '', { className: 'colpop-bar' });
    bar.append(apply, clear, close);
    panel.replaceChildren(mk('strong', tr('Sort')), mk('p', tr('You can also click a header, and Shift+click to add a criterion.'), { className: 'note' }), body, bar);
  };

  const filterPanel = (panel) => {
    const t = tools(panel.dataset.filterpick);
    if (!t) return;
    const columns = t.heads.filter((h) => !h.noFilter), list = mk('div', '', { className: 'colpop-body single' });
    const kindOf = (c) => ((t.heads.find((h) => h.col === c) || {}).num ? 'num' : 'text');
    const opsOf = (kind) => (kind === 'num' ? [['>=', '≥'], ['<=', '≤'], ['=', '=']] : [['contains', tr('contains')], ['is', tr('is')]]);
    const addRow = (f = {}) => {
      const col = mk('select', '', { ariaLabel: tr('Column') }), op = mk('select', '', { ariaLabel: tr('Condition') });
      const value = mk('input', '', { type: 'text', ariaLabel: tr('Value'), size: 10 });
      const remove = mk('button', '×', { type: 'button', className: 'secondary', ariaLabel: tr('Remove this filter') });
      col.append(...columns.map((h) => mk('option', h.label, { value: h.col })));
      const fill = () => { const before = op.value; op.replaceChildren(...opsOf(kindOf(col.value)).map(([v, l]) => mk('option', l, { value: v }))); if ([...op.options].some((o) => o.value === before)) op.value = before; };
      if (f.col) col.value = f.col;
      fill();
      if (f.op) op.value = f.op;
      value.value = f.value || '';
      col.onchange = fill;
      const row = mk('div', '', { className: 'colpop-row' });
      remove.onclick = () => row.remove();
      row.append(col, op, value, remove);
      list.append(row);
    };
    const now = t.getFilters();
    (now.length ? now : [{}]).forEach(addRow);
    const add = mk('button', tr('Add a filter'), { type: 'button', className: 'secondary' }), apply = mk('button', tr('Apply'), { type: 'button' });
    const clear = mk('button', tr('Clear'), { type: 'button', className: 'secondary' }), close = mk('button', tr('Close'), { type: 'button', className: 'secondary' });
    add.onclick = () => addRow();
    apply.onclick = () => {
      const out = [];
      let bad = null;
      [...list.children].forEach((row) => {
        const [col, op, input] = [row.children[0], row.children[1], row.children[2]];
        input.removeAttribute('aria-invalid');
        const v = input.value.trim();
        if (!v) return;
        if (numberOps.includes(op.value) && !Number.isFinite(Number(v.replace(',', '.')))) { input.setAttribute('aria-invalid', 'true'); bad = bad || input; return; }
        out.push({ col: col.value, op: op.value, value: numberOps.includes(op.value) ? v.replace(',', '.') : v });
      });
      if (bad) { bad.focus(); return; }
      panel.hidePopover(); t.setFilters(out);
    };
    clear.onclick = () => { panel.hidePopover(); t.setFilters([]); };
    close.onclick = () => panel.hidePopover();
    const bar = mk('div', '', { className: 'colpop-bar' });
    bar.append(apply, add, clear, close);
    panel.replaceChildren(mk('strong', tr('Filters')), mk('p', tr('All the conditions must hold. A missing figure fails a numeric condition.'), { className: 'note' }), list, bar);
  };

  // A form with data-confirm="text" asks for confirmation before it is sent (the delete buttons).
  document.addEventListener('submit', (e) => {
    const message = e.target.dataset && e.target.dataset.confirm;
    if (message && !window.confirm(message)) e.preventDefault();
  });

  // A button with data-copy="#id" puts the text of that element in the clipboard (the click itself is the user gesture it needs)
  // and says so on itself for two seconds, or says it could not.
  document.addEventListener('click', async (e) => {
    const button = e.target.closest('[data-copy]');
    if (!button) return;
    if (!button.dataset.label) { button.dataset.label = button.textContent; button.style.minWidth = button.offsetWidth + 'px'; }
    let copied = true;
    try { await navigator.clipboard.writeText(document.querySelector(button.dataset.copy).textContent); } catch { copied = false; }
    button.textContent = tr(copied ? 'Copied ✓' : 'Copy failed: select the text yourself');
    clearTimeout(button.copyTimer);
    button.copyTimer = setTimeout(() => { button.textContent = button.dataset.label; }, 2000);
  });

  // A row of tabs wider than the screen fades on the right while a tab is out of sight, and opens on the current tab.
  document.querySelectorAll('.tabs').forEach((t) => {
    const fade = () => t.classList.toggle('more', t.scrollLeft + t.clientWidth < t.scrollWidth - 4);
    t.querySelector('[aria-current]')?.scrollIntoView({ inline: 'center', block: 'nearest' });
    fade(); t.addEventListener('scroll', fade, { passive: true }); window.addEventListener('resize', fade);
  });

  // The Generate buttons. A button inside .llm-generate stays off until a model is ticked, and says so (data-wait) or names the model (data-ready) or counts them (data-ready-many); one without
  // boxes (the correction of a refused answer) only follows the state of the gateway. The state is what the Check the gateway button last found: off, every button stays off (the line
  // beside them says why) and, on a page that prepares a prompt, the Copy button takes the strong place.
  let gatewayOff = false;
  const syncGenerate = (button) => {
    const box = button.closest('.llm-generate');
    const ticked = box ? [...box.querySelectorAll('[data-llm-model]:checked')].map((c) => c.value) : null;
    button.disabled = gatewayOff || (ticked ? ticked.length === 0 : false);
    if (!ticked) return;
    box.querySelector('[data-llm-field]').value = JSON.stringify(ticked);
    const text = button.querySelector('[data-generate-text]');
    if (text) text.textContent = !ticked.length ? button.dataset.wait : ticked.length === 1 ? button.dataset.ready.replace('{model}', ticked[0]) : button.dataset.readyMany.replace('{n}', ticked.length);
  };
  const syncAllGenerate = () => document.querySelectorAll('[data-generate]').forEach(syncGenerate);
  // The models ticked last are ticked again on the next prompt page (this browser only); the very first time none is.
  const rememberedModels = () => { try { return JSON.parse(localStorage.getItem('llm:models')) || []; } catch (e) { return []; } };
  document.querySelectorAll('[data-llm-model]').forEach((c) => { c.checked = rememberedModels().includes(c.value); });
  document.addEventListener('change', (e) => {
    if (!e.target.matches('[data-llm-model]')) return;
    localStorage.setItem('llm:models', JSON.stringify([...document.querySelectorAll('[data-llm-model]:checked')].map((c) => c.value)));
    syncGenerate(e.target.closest('.llm-generate').querySelector('[data-generate]'));
  });
  document.addEventListener('llm-status', (e) => {
    gatewayOff = !e.detail.online;
    syncAllGenerate();
    if (gatewayOff) document.querySelectorAll('details.by-hand').forEach((d) => { d.open = true; });  // the way by hand is the only one left
    document.querySelectorAll('.prompt-actions [data-generate]').forEach((b) => b.classList.toggle('primary-fixed', !gatewayOff));
    document.querySelectorAll('.prompt-actions [data-copy]').forEach((b) => { b.classList.toggle('secondary', !gatewayOff); b.classList.toggle('primary-fixed', gatewayOff); });
  });
  window.addEventListener('pageshow', syncAllGenerate); // the browser gives back a chosen model when the owner returns to the page
  syncAllGenerate();

  // "Paste your answer" (macro paste_card): the button stays off until the model is named, then reads the clipboard into the box of the form and sends the form. When the browser does not
  // allow the read (or the clipboard is empty) the page says so and opens the box to paste by hand.
  const pasteSync = (form) => {
    const button = form.querySelector('[data-paste]');
    if (!button) return;
    const named = form.elements.model_label.value.trim() !== '';
    button.disabled = !named;
    button.querySelector('[data-paste-text]').textContent = named ? button.dataset.ready : button.dataset.wait;
  };
  document.addEventListener('input', (e) => { if (e.target.name === 'model_label' && e.target.form) pasteSync(e.target.form); });
  window.addEventListener('pageshow', () => document.querySelectorAll('form.paste').forEach(pasteSync));
  document.querySelectorAll('form.paste').forEach(pasteSync);
  document.addEventListener('click', async (e) => {
    const button = e.target.closest('[data-paste]');
    if (!button) return;
    const form = button.form, status = form.querySelector('[data-paste-status]');
    const stop = (message, open) => { status.textContent = message; status.classList.add('error'); if (open) form.querySelector('details').open = true; };
    let text = '';
    try { text = await navigator.clipboard.readText(); } catch { return stop(button.dataset.denied, true); }
    if (!text.trim()) return stop(button.dataset.empty, false);
    form.elements.text.value = text;
    button.disabled = true;
    button.querySelector('[data-paste-text]').textContent = button.dataset.checking;
    form.requestSubmit();
  });

  // The "Columns" panel of a table (macro colpicker): the th/td of a choosable column carry data-c (and data-x when it starts hidden), the table sits in data-colset.
  // What the owner changes from that start is kept in this browser, per table: {on: [columns shown], off: [columns hidden]}. A style sheet applies it, so a table that
  // HTMX replaces keeps it. The panel is built when it opens, from the headers of the table as it is then.
  const colState = (key) => { try { return JSON.parse(localStorage.getItem('cols:' + key)) || {}; } catch (e) { return {}; } };
  const colStyle = (key) => {
    let style = document.getElementById('colstyle-' + key);
    if (!style) { style = document.createElement('style'); style.id = 'colstyle-' + key; document.head.append(style); }
    const { on = [], off = [] } = colState(key);
    const rule = (c, show) => `[data-colset="${key}"] :is(th, td)[data-c="${c}"]{display:${show ? 'table-cell' : 'none'}}`;
    style.textContent = on.map((c) => rule(c, true)).join('') + off.map((c) => rule(c, false)).join('');
  };
  const colSave = (key, state) => { localStorage.setItem('cols:' + key, JSON.stringify(state)); colStyle(key); };
  const colPanel = (panel) => {
    const key = panel.dataset.colpick;
    const heads = [...document.querySelectorAll(`[data-colset="${key}"] thead th[data-c]`)];
    const groups = new Map();
    heads.forEach((th) => groups.set(th.dataset.g || '', [...(groups.get(th.dataset.g || '') || []), th]));
    const make = (tag, text, attrs = {}) => Object.assign(document.createElement(tag), { textContent: text, ...attrs });
    const bar = make('div', '', { className: 'colpop-bar' });
    const reset = make('button', tr('Essential'), { type: 'button', className: 'secondary' });
    const all = make('button', tr('All'), { type: 'button', className: 'secondary' });
    const close = make('button', tr('Close'), { type: 'button', className: 'secondary' });
    reset.onclick = () => { localStorage.removeItem('cols:' + key); colStyle(key); colPanel(panel); };
    all.onclick = () => { colSave(key, { on: heads.filter((th) => th.hasAttribute('data-x')).map((th) => th.dataset.c), off: [] }); colPanel(panel); };
    close.onclick = () => panel.hidePopover();
    bar.append(reset, all, close);
    const body = make('div', '', { className: 'colpop-body' });
    groups.forEach((list, name) => {
      const set = make('fieldset');
      if (name) set.append(make('legend', name));
      list.forEach((th) => {
        const box = make('input', '', { type: 'checkbox', checked: getComputedStyle(th).display !== 'none' });
        box.onchange = () => {
          const state = colState(key), on = new Set(state.on), off = new Set(state.off), c = th.dataset.c;
          on.delete(c); off.delete(c);
          if (box.checked && th.hasAttribute('data-x')) on.add(c);
          if (!box.checked && !th.hasAttribute('data-x')) off.add(c);
          colSave(key, { on: [...on], off: [...off] });
        };
        const label = make('label');
        label.append(box, ' ' + th.textContent.trim());
        set.append(label);
      });
      body.append(set);
    });
    panel.replaceChildren(make('strong', tr('Columns shown')), body, bar);
  };
  document.querySelectorAll('[data-colpick]').forEach((p) => colStyle(p.dataset.colpick));
  document.addEventListener('toggle', (e) => {
    if (e.newState !== 'open') return;
    if (e.target.matches('[data-colpick]')) colPanel(e.target);
    else if (e.target.matches('[data-sortpick]')) sortPanel(e.target);
    else if (e.target.matches('[data-filterpick]')) filterPanel(e.target);
  }, true);

  // A page that is slow to come shows a bar at the top (the stylesheet shows it only after a short delay): the click on a link of this site, or a form sent.
  const loading = () => document.body.classList.add('loading');
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[href]');
    if (!a || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || a.target === '_blank' || a.hasAttribute('download')) return;
    const url = new URL(a.href, location);
    if (url.origin === location.origin && (url.pathname !== location.pathname || url.search !== location.search)) loading();
  });
  document.addEventListener('submit', (e) => { if (!e.defaultPrevented && !e.target.hasAttribute('hx-post') && !e.target.hasAttribute('hx-get')) loading(); });
  window.addEventListener('pageshow', () => document.body.classList.remove('loading')); // back to a page kept by the browser

  // An explanation in <details class="howto" data-howto="page"> is open on the first visit of that page, then folded: the owner has read it, and can open it again.
  document.querySelectorAll('details.howto').forEach((d) => {
    const seen = 'howto:' + d.dataset.howto;
    d.open = !localStorage.getItem(seen);
    localStorage.setItem(seen, '1');
  });

  // The time a run has lasted: every [data-since="ISO time"] shows m:ss and the clock runs by itself, also in what htmx swaps in.
  const tick = () => document.querySelectorAll('[data-since]').forEach((el) => {
    const start = Date.parse(el.dataset.since);
    if (start) { const s = Math.max(0, Math.round((Date.now() - start) / 1000)); el.textContent = Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); }
  });
  setInterval(tick, 1000);
  document.addEventListener('htmx:afterSwap', tick);
  tick();

  // Toasts: a short message in a corner. A confirmation leaves by itself after data-seconds, an error stays until it is closed.
  const area = document.getElementById('toasts');
  const toast = (message, kind = 'ok', link = null) => {
    const el = document.createElement('div');
    el.className = 'toast ' + kind;
    el.setAttribute('role', kind === 'bad' ? 'alert' : 'status');
    const icon = document.createElement('span');
    icon.className = 'toast-ico';
    icon.innerHTML = '<svg class="icon" aria-hidden="true"><use href="#i-' + (kind === 'bad' ? 'alert' : kind === 'info' ? 'info' : 'check') + '"/></svg>';
    const text = document.createElement('span');
    text.textContent = message;
    el.append(icon, text);
    if (link) { const a = document.createElement('a'); a.href = link.href; a.textContent = link.label; el.append(a); }
    const close = document.createElement('button');
    close.type = 'button'; close.className = 'toast-close'; close.textContent = '×'; close.setAttribute('aria-label', tr('Close'));
    close.addEventListener('click', () => el.remove());
    el.append(close);
    area.append(el);
    if (kind !== 'bad') {
      let timer = setTimeout(() => el.remove(), area.dataset.seconds * 1000);
      el.addEventListener('mouseenter', () => clearTimeout(timer));
      el.addEventListener('mouseleave', () => { timer = setTimeout(() => el.remove(), area.dataset.seconds * 1000); });
    }
  };
  document.addEventListener('toast', (e) => toast(e.detail.m, e.detail.k)); // an htmx answer says so with the HX-Trigger header
  const flash = document.cookie.split('; ').find((c) => c.startsWith('flash=')); // a redirect says so with a cookie, read once
  if (flash) {
    document.cookie = 'flash=; path=/; max-age=0';
    try { const f = JSON.parse(decodeURIComponent(flash.slice(6))); toast(f.m, f.k); } catch { /* an unreadable message is dropped */ }
  }

  // A run that was in the menu and is gone has finished: say so, unless the page of that run is the one open (it shows the result itself).
  const jobsOf = () => JSON.parse(document.getElementById('activity').dataset.jobs);
  let running = jobsOf();
  document.addEventListener('htmx:afterSwap', (e) => {
    if (e.target.id !== 'activity') return;
    const now = jobsOf();
    running.filter((j) => !now.some((n) => n.key === j.key) && new URL(j.href, location).pathname !== location.pathname)
      .forEach((j) => toast(tr('{label} is finished').replace('{label}', j.label), 'ok', {href: j.href, label: tr('See the result')}));
    running = now;
  });

  // A form with data-busy-label (and a note in data-busy) shows at once that it was sent: its button turns into a spinner and the note appears.
  document.addEventListener('submit', (e) => {
    const form = e.target, button = form.querySelector('button');
    if (!form.dataset.busyLabel || form.dataset.sent || !button) return;
    form.dataset.sent = '1';
    button.classList.add('busy');
    button.textContent = form.dataset.busyLabel;
    setTimeout(() => { button.disabled = true; }, 0); // after the browser has read the form
    if (form.dataset.busy) {
      const note = document.createElement('p');
      note.className = 'op-inline'; note.setAttribute('role', 'status');
      note.innerHTML = '<span class="spinner" aria-hidden="true"></span><span></span> <span data-since="' + new Date().toISOString() + '"></span>';
      note.children[1].textContent = form.dataset.busy;
      form.after(note);
      tick();
    }
  });

  document.addEventListener('htmx:afterSwap', (e) => { enhance(e.target); showAllTools(document); });
  enhance(document);
  showAllTools(document);
})();
