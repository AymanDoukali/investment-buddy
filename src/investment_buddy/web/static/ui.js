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

  const numeric =/^(n\/a|[+\-−]?\d[\d.,]*(\s?%)?)$/;
  const text = (cell) => (cell.dataset.v !== undefined ? cell.dataset.v : cell.textContent).trim();
  const value = (t) => parseFloat(t.replace('−', '-').replace(/[^\d.+\-]/g, ''));

  // A column whose every filled cell is a number (or n/a) is right-aligned; a sortable table gets a button in each header.
  const enhance = (root) => {
    root.querySelectorAll('table').forEach((table) => {
      const head = table.tHead && table.tHead.rows[0];
      if (!head) return;
      const width = head.cells.length;
      const rows = [...table.tBodies].flatMap((b) => [...b.rows]).filter((r) => r.cells.length === width);
      const foot = table.tFoot ? [...table.tFoot.rows].filter((r) => r.cells.length === width) : [];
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

  document.addEventListener('click', (e) => {
    const button = e.target.closest('.th-btn');
    if (!button) return;
    const th = button.closest('th'), table = th.closest('table'), index = th.cellIndex;
    const ascending = th.getAttribute('aria-sort') !== 'ascending';
    table.querySelectorAll('th').forEach((h) => h.removeAttribute('aria-sort'));
    th.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
    const body = table.tBodies[0];
    const key = (row) => { const t = text(row.cells[index]); return th.dataset.type === 'num' ? value(t) : t.toLowerCase(); };
    const rows = [...body.rows].filter((r) => r.cells.length === th.parentElement.cells.length);
    rows.sort((a, b) => {
      const x = key(a), y = key(b);
      if (th.dataset.type === 'num') {  // n/a goes last whichever the direction
        if (Number.isNaN(x) || Number.isNaN(y)) return Number.isNaN(x) - Number.isNaN(y);
        return ascending ? x - y : y - x;
      }
      return ascending ? x.localeCompare(y) : y.localeCompare(x);
    });
    body.append(...rows);
  });

  document.addEventListener('input', (e) => {
    const field = e.target.closest('[data-filter]');
    if (!field) return;
    const rows = [...document.querySelector(field.dataset.filter).tBodies[0].rows];
    const q = field.value.trim().toLowerCase();
    let shown = 0;
    rows.forEach((r) => { r.hidden = Boolean(q) && !r.textContent.toLowerCase().includes(q); if (!r.hidden) shown++; });
    const count = document.querySelector(field.dataset.count);
    if (count) count.textContent = q ? shown + ' ' + tr('of') + ' ' + rows.length : rows.length + ' ' + tr('rows');
  });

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
  document.addEventListener('toggle', (e) => { if (e.newState === 'open' && e.target.matches('[data-colpick]')) colPanel(e.target); }, true);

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

  document.addEventListener('htmx:afterSwap', (e) => enhance(e.target));
  enhance(document);
})();
