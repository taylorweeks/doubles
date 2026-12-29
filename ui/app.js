'use strict';
const $ = (id) => document.getElementById(id);
// The app answers at this page's own address (app.py). Long jobs are started, then asked about until they're done.
const ask = async (name, ...args) => {
  const r = await (await fetch(name, { method: 'POST', body: JSON.stringify(args) })).json();
  if (r.error) throw new Error(r.error);
  return r.ok;
};
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
async function job(id, onProgress) {
  for (;;) {
    const j = await ask('look_in', id);
    if (j.done) { if (j.error) throw new Error(j.error); return j.result; }
    if (j.progress) onProgress(j.progress);
    await pause(150);
  }
}
let mac = false, usual = [], folders = [], groups = [], whole = [], scanNo = 0;
let mode = 'similar', showing = 'all', view = 'grid', opened = null, visible = [], drawn = 0;
const out = new Set();              // the files marked for removal
const byId = new Map();

// ---- words and numbers ----
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const num = (n) => n.toLocaleString();
const many = (n, one, more = one + 's') => `${num(n)} ${n === 1 ? one : more}`;
function size(b) {
  const k = mac ? 1000 : 1024, u = ['bytes', 'KB', 'MB', 'GB', 'TB']; let i = 0;
  while (b >= k && i < 4) { b /= k; i++; }
  return `${b.toLocaleString(undefined, { maximumFractionDigits: i > 2 ? 1 : b < 10 && i > 1 ? 1 : 0 })} ${u[i]}`;
}
const bulk = (files) => size(files.reduce((n, f) => n + f.size, 0));
const clock = (s) => { s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = String(s % 60).padStart(2, '0'); return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}`; };
const bin = () => (mac ? 'Trash' : 'Recycle Bin');
const base = (p) => p.split(/[\\/]/).filter(Boolean).pop() || p;
// "Pictures / Old backup" says more than the start of a long path. The full path is in the tooltip.
function placeOf(dir) {
  const root = folders.filter((r) => dir === r || dir.startsWith(r.replace(/[\\/]$/, '') + dir[r.replace(/[\\/]$/, '').length])).sort((a, b) => a.length - b.length)[0];
  if (!root) return dir;
  const rest = dir.slice(root.length).split(/[\\/]/).filter(Boolean), all = [base(root), ...rest];
  return all.length > 4 ? [all[0], '…', ...all.slice(-2)].join(' / ') : all.join(' / ');
}
const show = (id) => { for (const s of document.querySelectorAll('.screen')) s.hidden = s.id !== id; if (id !== 'results') $('tray').hidden = true; scrollTo(0, 0); };
const say = (text = '', bad) => { $('start-note').textContent = text; $('start-note').classList.toggle('bad', !!bad); };
const pressed = (box, key, value) => { for (const b of $(box).querySelectorAll('button')) b.setAttribute('aria-pressed', b.dataset[key] === value); };

// ---- light and dark ----
const system = matchMedia('(prefers-color-scheme: dark)');
const isDark = () => (document.documentElement.dataset.theme || (system.matches ? 'dark' : 'light')) === 'dark';
function paintTheme() {
  document.documentElement.classList.toggle('is-dark', isDark());
  const t = isDark() ? 'Use light mode' : 'Use dark mode'; $('theme').title = t; $('theme').setAttribute('aria-label', t);
}
$('theme').onclick = () => { const t = isDark() ? 'light' : 'dark'; document.documentElement.dataset.theme = t; paintTheme(); ask('set_theme', t); };
system.addEventListener('change', paintTheme); paintTheme();

// ---- start ----
function drawFolders() {
  $('folders').replaceChildren(...folders.map((p) => {
    const li = el('li'), x = el('button', 'link', 'Remove'); li.title = p; const name = usual.find((u) => u.path === p)?.label || base(p);
    x.setAttribute('aria-label', `Remove ${name} from the list`); x.onclick = () => { folders = folders.filter((f) => f !== p); drawFolders(); };
    li.append(el('span', '', name), x); return li;
  }));
  $('add-text').textContent = folders.length ? 'Add another folder' : 'Choose a folder, or drop one here'; $('drop').classList.toggle('empty', !folders.length);
  const left = usual.filter((u) => !folders.includes(u.path));   // one click adds one of the computer's own folders
  $('usual').hidden = !left.length;
  $('usual').replaceChildren('Or add', ...left.map((u) => { const b = el('button', 'chip', u.label); b.onclick = () => addFolders([u.path]); b.title = `Also look in your ${u.label} folder`; b.setAttribute('aria-label', `Add your ${u.label} folder`); return b; }));
  $('scan').disabled = !folders.length;
}
async function addFolders(list) {
  const ok = await ask('check_folders', list);
  if (list.length && !ok.length) say('Only folders can be added, not single files.', true); else say();
  folders = [...new Set([...folders, ...ok])]; drawFolders();
}
const MODES = ['exact', 'similar', 'deep'];
function setMode(m) { mode = m; pressed('modes', 'mode', m); }
$('modes').onclick = (e) => { const m = e.target.closest('button')?.dataset.mode; if (m) setMode(m); };
$('add').onclick = async () => addFolders(await ask('pick_folders'));
for (const t of ['dragover', 'drop', 'dragleave']) addEventListener(t, async (e) => {
  e.preventDefault();
  if ($('start').hidden) return;
  $('drop').classList.toggle('over', t === 'dragover');
  if (t !== 'drop') return;
  for (let i = 0; i < 10; i++) {   // the app is told where the folders are (window.py), a moment after this page is
    await pause(150);
    const got = await ask('take_dropped');
    if (got.length) return addFolders(got);
  }
});

// ---- scanning ----
const PHASES = {
  listing: ['Looking for photos and videos', (p) => `${many(p.done, 'file')} so far`],
  exact: ['Checking for exact copies', (p) => `${num(p.done)} of ${many(p.total, 'file')} with a matching size`],
  verify: ['Confirming exact copies', (p) => `${size(p.done)} of ${size(p.total)} compared byte by byte`],
  photos: ['Studying your photos', (p) => `${num(p.done)} of ${many(p.total, 'photo')}`],
  videos: ['Reading your videos', (p) => `${num(p.done)} of ${many(p.total, 'video')}`],
  frames: ['Looking inside videos of the same length', (p) => `${num(p.done)} of ${many(p.total, 'video')}`],
  closer: ['Looking closer at the matches', (p) => `${num(p.done)} of ${num(p.total)}`],
  parts: ['Looking for crops and edits', (p) => `${num(p.done)} of ${num(p.total)} possible matches checked`],
  mirrors: ['Looking for mirrored crops and edits', (p) => `${num(p.done)} of ${num(p.total)} possible matches checked`],
  sound: ['Listening to your videos', (p) => `${num(p.done)} of ${many(p.total, 'video')}`],
  rhythm: ['Watching your videos', (p) => `${num(p.done)} of ${many(p.total, 'video')}`],
  clips: ['Looking for clips from longer videos', (p) => `${num(p.done)} of ${num(p.total)} possible matches checked`],
  stills: ['Looking for photos taken from videos', (p) => `${num(p.done)} of ${many(p.total, 'photo')}`],
  comparing: ['Matching up copies', (p) => `${num(p.done)} of ${num(p.total)} compared`],
};
let phase = null, since = 0;
const progress = (p) => {
  const [title, text] = PHASES[p.phase];
  if (phase !== p.phase) { phase = p.phase; since = Date.now(); $('phase').textContent = title; }
  const known = p.total > 0, f = known ? Math.min(1, p.done / p.total) : 0, spent = (Date.now() - since) / 1000;
  $('bar').classList.toggle('unknown', !known);
  $('bar').firstElementChild.style.width = known ? `${f * 100}%` : '';
  if (known) $('bar').setAttribute('aria-valuenow', Math.round(f * 100)); else $('bar').removeAttribute('aria-valuenow');
  let t = text(p);
  if (known && spent > 5 && f > 0.03 && f < 1) { const left = spent * (1 - f) / f; t += left < 60 ? ', under a minute left' : `, about ${many(Math.round(left / 60), 'minute')} left`; }
  $('phase-detail').textContent = t;
};
$('scan').onclick = async () => {
  phase = null; $('cancel').disabled = false; show('working');
  try {
    const r = await job(await ask('scan', folders, mode), progress);
    if (!r) { say('Scan cancelled. What was checked is remembered, so next time is faster.'); return show('start'); }
    openResults(r);
  } catch (e) { say(e.message, true); show('start'); }
};
$('cancel').onclick = () => { $('cancel').disabled = true; $('phase').textContent = 'Stopping'; ask('cancel'); };
$('again').onclick = () => { say(); show('start'); };

// ---- results ----
// A crop, a clip or an edit isn't a spare copy: it's shown, but only ever marked by hand. `extras` are the plain ones.
const extras = (g) => g.files.filter((f) => f !== best(g) && !f.note);
// What each way of marking many at once would mark in a group. If the best one was marked by hand, the one chosen instead
// still stays. A changed version that may hold more than the best does is left for a person to mark: a collage or a clip that
// runs on past the longer video (`more`), or a crop with more pixels than the whole.
const PICKS = {
  exact: ['Mark the copies that are the same byte for byte', () => false],
  copies: ['Mark every copy, and keep the best of each', (f) => !f.note],
  changed: ['Mark every copy, crop, edit and clip, and keep the best of each. Any that may hold more than the best one, such as collages, are left to you', (f, keep) => !f.more && !(pixels(f) > 1.02 * pixels(keep) && !f.note.startsWith('Enlarged'))],
};
const best = (g) => g.files.find((f) => !f.note) || g.files[0];
const marked = (g) => g.files.filter((f) => out.has(f));
const mark = (g, files) => { g.files.forEach((f) => out.delete(f)); files.forEach((f) => out.add(f)); paint(g); };   // just these
function wanted(g, pick) {
  const left = g.files.filter((f) => !out.has(f)), b = best(g), keep = left.includes(b) ? b : left.find((f) => !f.note) || left[0];
  if (keep.note && !b.note) return marked(g);   // only a changed one is being kept, by choice
  const seen = new Set(), fits = keep.note ? () => false : PICKS[pick][1], go = new Set();
  // (of files that are the same, one that isn't marked yet is the one that stays)
  for (const f of new Set([keep, ...left, ...g.files])) { if (f !== keep && (seen.has(f.variant) || fits(f, keep))) go.add(f); seen.add(f.variant); }
  return g.files.filter((f) => go.has(f));
}
function openResults(r) {
  groups = r.groups; whole = r.folders; scanNo++; out.clear(); index(); showing = 'all'; opened = null;
  // Byte-for-byte copies are safe to mark straight away. The rest wait for a person to look.
  for (const g of groups) for (const f of wanted(g, 'exact')) out.add(f);
  checked = `${many(r.totals.photos, 'photo')} and ${many(r.totals.videos, 'video')} checked`;
  notices(r.skipped); show('results'); refresh();
}
let checked = '';
function index() { byId.clear(); for (const g of groups) for (const f of g.files) { f.group = g; byId.set(f.id, f); } }
function notices(s) {
  const list = [], one = (n, a, b) => (n === 1 ? a : b);
  if (s.unreadableFolders.length) list.push(`${many(s.unreadableFolders.length, 'folder')} couldn’t be opened, including “${base(s.unreadableFolders[0])}”.` + (mac ? ' Allow Doubles under System Settings, Privacy & Security, Files and Folders, then scan again.' : ''));
  if (s.cloud) list.push(`${many(s.cloud, 'file')} skipped: stored only online. Download ${one(s.cloud, 'it', 'them')} first to include ${one(s.cloud, 'it', 'them')}.`);
  if (s.libraries.length) list.push(`“${base(s.libraries[0])}”${s.libraries.length > 1 ? ` and ${many(s.libraries.length - 1, 'other library', 'other libraries')}` : ''} skipped, as removing files inside a photo library can damage it.${mac ? ' In Photos, use Utilities, Duplicates.' : ''}`);
  if (s.unreadable) list.push(`${many(s.unreadable, 'file')} couldn’t be read, so ${one(s.unreadable, 'it was', 'they were')} left alone.`);
  $('notices').replaceChildren(...list.map((t) => el('p', 'notice', t)));
}
const FITS = { all: () => true, folders: () => false, photo: (g) => g.kind === 'photo', video: (g) => g.kind === 'video', changed: (g) => g.files.some((f) => f.note) };
function refresh() {
  visible = groups.filter(FITS[showing]); drawn = 0; $('list').replaceChildren(); $('list').className = view; pressed('views', 'view', view);
  if (!visible.includes(opened)) opened = null;
  const spare = groups.flatMap(extras), changed = groups.reduce((n, g) => n + g.files.filter((f) => f.note).length, 0);
  $('sum').textContent = spare.length ? `${many(spare.length, 'extra copy', 'extra copies')}, ${bulk(spare)}` : groups.length ? 'No plain copies left' : 'No duplicates';
  $('sum-sub').textContent = checked + (changed ? `, ${many(changed, 'changed version')} found` : '') + (groups.length ? '. Click one to see its copies.' : '.');
  $('filters').hidden = $('views').hidden = !groups.length; pressed('filters', 'show', showing);
  $('filters').querySelector('[data-show=folders]').hidden = !whole.length; $('filters').querySelector('[data-show=changed]').hidden = !changed;
  drawWhole();
  if (!visible.length && showing !== 'folders') $('list').append(el('p', 'empty soft', groups.length ? 'Nothing here.' : 'Every file in those folders is one of a kind.'));
  drawMore(); tally();
}
function drawWhole() {
  const list = showing === 'folders' ? whole : showing === 'all' ? whole.slice(0, 3) : [];
  $('folder-list').replaceChildren(...list.map((w) => {
    const d = el('div', 'folder'), p = el('p'), left = w.total - w.ids.length; d.title = w.dir;
    p.append(el('b', '', base(w.dir)), ` is ${left ? 'nearly all' : 'all'} in ${placeOf(w.where)}${w.others ? ` and ${many(w.others, 'other folder')}` : ''} too. `, el('span', 'soft', `${num(w.ids.length)} of ${many(w.total, 'file')}, ${size(w.size)}`)); d.append(p);
    if (left) { const o = el('button', 'link', `${num(left)} only here`); o.onclick = () => { $('only-title').textContent = `Only in ${base(w.dir)}`; $('only-list').replaceChildren(...w.only.map((x) => { const li = el('li', '', base(x)); li.title = x; return li; })); $('only').showModal(); }; d.append(o); }
    const files = w.ids.map((i) => byId.get(i)), done = files.every((f) => out.has(f)), m = el('button', 'btn', done ? 'Unmark' : `Mark ${many(w.ids.length, 'copy', 'copies')}`);
    m.onclick = () => {
      const mine = new Set(files), touched = new Set(files.map((f) => f.group));
      for (const g of touched) {
        const here = g.files.filter((f) => mine.has(f)), away = g.files.filter((f) => !f.note && !mine.has(f));
        if (done) here.forEach((f) => out.delete(f));
        else if (away.length) { if (away.every((f) => out.has(f))) out.delete(away[0]); here.forEach((f) => out.add(f)); }
        paint(g);
      }
      drawWhole(); tally();
    };
    d.append(m); return d;
  }));
}
$('only-ok').onclick = () => $('only').close();
const end = new IntersectionObserver((e) => { if (e.at(-1).isIntersecting && !$('results').hidden && drawn < visible.length) drawMore(); }, { rootMargin: '1200px' });
function drawMore() {
  const next = visible.slice(drawn, drawn + 60); drawn += next.length;
  $('list').append(...next.flatMap((g) => (g === opened ? [drawCard(g), drawGroup(g)] : [drawCard(g)])));
  end.unobserve($('more')); end.observe($('more'));   // (looked at afresh: on a big screen the end can be in view still)
}

const pixels = (f) => f.w * f.h;
const facts = (f) => (f.w ? `${f.w} × ${f.h}, ` : '') + size(f.size);
const dated = (f) => (f.taken ? `Taken ${new Date(f.taken).toLocaleDateString(undefined, { timeZone: f.kind === 'photo' ? 'UTC' : undefined })}` : `Saved ${new Date(f.date).toLocaleDateString()}`);
function nameLine(n) {   // keep the end of long names visible, since that is where copies differ
  const p = el('p', 'name'), cut = n.length > 24 ? n.length - 9 : n.length; p.title = n;
  p.append(el('span', '', n.slice(0, cut))); if (cut < n.length) p.append(el('span', 'tail', n.slice(cut)));
  return p;
}
const act = (text, fn) => { const b = el('button', 'link', text); b.onclick = fn; return b; };
// Pictures load as they come near, and those scrolled past before they could are let go: a web view asks for only a few
// things at a time, so hundreds of them waiting would hold up every button.
const near = new IntersectionObserver((seen) => { for (const { target: i, isIntersecting } of seen) if (!isIntersecting) { if (!i.complete) i.removeAttribute('src'); } else if (!i.src) i.src = i.dataset.src; }, { rootMargin: '600px' });
const picture = (f) => { const i = el('img'); i.alt = ''; i.dataset.src = `small/${f.id}?v=${scanNo}`; i.onload = () => near.unobserve(i); i.onerror = () => i.replaceWith('No preview'); near.observe(i); return i; };
// What a group's other files are, in a few words: "3 copies", "2 copies, 1 changed".
function others(g) {
  const plain = extras(g).length, changed = g.files.length - 1 - plain;
  return [plain && many(plain, 'copy', 'copies'), changed && `${num(changed)} changed`].filter(Boolean).join(', ');
}
// One tile (or one row, in a list) for each group: its best file. Clicking it opens the rest underneath.
function drawCard(g) {
  const f = best(g), c = el('div', 'card'), b = el('button', 'cover'); c.dataset.c = g.id;
  const pic = el('span', 'thumb'); pic.append(picture(f)); if (f.kind === 'video' && f.dur) pic.append(el('span', 'len', clock(f.dur)));
  b.append(pic, nameLine(f.name), el('span', 'line count', others(g)), el('span', 'line place', placeOf(f.dir)), el('span', 'line frees')); b.title = f.path;
  b.onclick = () => openGroup(opened === g ? null : g);
  c.append(b); paintCard(g, c); return c;
}
function paintCard(g, c = document.querySelector(`[data-c="${g.id}"]`)) {
  if (!c) return;
  const going = marked(g), b = c.querySelector('.cover');
  c.classList.toggle('open', opened === g); b.setAttribute('aria-expanded', opened === g);
  c.querySelector('.frees').textContent = going.length ? `${num(going.length)} marked, ${bulk(going)}` : '';
  b.setAttribute('aria-label', `${best(g).name}, ${others(g)}${going.length ? `, ${num(going.length)} marked` : ''}`);
}
function openGroup(g) {
  const was = opened; opened = g;
  if (was) { document.querySelector(`[data-g="${was.id}"]`)?.remove(); paintCard(was); }
  if (!g) return;
  const c = document.querySelector(`[data-c="${g.id}"]`); if (!c) return;
  const s = drawGroup(g); c.after(s); paintCard(g, c);
  s.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
}
addEventListener('keydown', (e) => { if (e.key === 'Escape' && opened && !document.querySelector('dialog[open]')) { const g = opened; openGroup(null); document.querySelector(`[data-c="${g.id}"] .cover`)?.focus(); } });
$('views').onclick = (e) => { const v = e.target.closest('button')?.dataset.view; if (v && v !== view) { view = v; ask('set_view', v); refresh(); } };

function drawGroup(g) {
  const s = el('section', 'group'), h = el('header'); s.dataset.g = g.id;
  h.append(el('p', 'free'), el('p', 'caution'));
  // (everything else goes, changed versions too: they're all in view here, and a person asked)
  h.append(act('Keep only the best', () => { mark(g, g.files.filter((f) => f !== best(g))); tally(); }));
  h.append(act('Keep all', () => { mark(g, []); tally(); }));
  const strip = el('div', 'strip');
  g.files.forEach((f) => {
    const d = el('div', 'shot'); d.dataset.f = f.id;
    const b = el('button', 'frame'); b.append(picture(f)); if (f.kind === 'video' && f.dur) b.append(el('span', 'len', clock(f.dur)));
    b.insertAdjacentHTML('beforeend', '<svg aria-hidden="true"><use href="#cross"/></svg>'); b.onclick = () => openViewer(g, f); b.title = 'Enlarge'; b.setAttribute('aria-label', `Enlarge ${f.name}`);
    const x = el('button', 'mark'); x.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7l10 10M17 7 7 17"/></svg>'; x.onclick = () => toggle(f);
    const where = el('p', 'line', placeOf(f.dir)); where.title = f.dir;
    const size = el('p', 'line', facts(f)); size.title = dated(f);
    d.append(b, x, nameLine(f.name), where, size);
    if (f === best(g)) d.append(el('p', 'line what', 'Best copy')); else if (f.note) d.append(el('p', 'line what', f.note)); else if (f.from) d.append(el('p', 'line', f.from));
    const acts = el('div', 'acts'); acts.append(act(mac ? 'Show in Finder' : 'Show in folder', () => ask('reveal', f.id)));
    d.append(acts); strip.append(d);
  });
  s.append(h, strip); paint(g, s); return s;
}
function toggle(f) {
  if (out.has(f)) out.delete(f);
  else {
    const left = f.group.files.filter((x) => !out.has(x));
    // Marking the last one kept would lose the picture, so keep the best of the others in its place.
    if (left.length === 1) out.delete(f.group.files.find((x) => x !== f));
    out.add(f);
  }
  paint(f.group); tally();
}
// Only a smaller copy, or only a part or a changed version, is left of something better.
const honest = (g) => g.files.filter((f) => !f.note.startsWith('Enlarged'));
const losesQuality = (g) => {
  const kept = g.files.filter((f) => !out.has(f));
  if (kept.includes(best(g))) return false;
  return (g.files.some((f) => !f.note) && !kept.some((f) => !f.note)) || Math.max(...kept.map(pixels)) < 0.98 * Math.max(...honest(g).filter((f) => f.kind === kept[0].kind).map(pixels));
};
// Something marked shows more than the best copy does, and nothing like it is staying.
const losesMore = (g) => g.files.some((f) => f.more && out.has(f) && !g.files.some((x) => x.variant === f.variant && !out.has(x)));
function paint(g, s = document.querySelector(`[data-g="${g.id}"]`)) {
  paintCard(g);
  if (!s) return;
  for (const f of g.files) {
    const d = s.querySelector(`[data-f="${f.id}"]`), o = out.has(f); d.classList.toggle('out', o);
    const x = d.querySelector('.mark'); x.setAttribute('aria-pressed', o); x.title = o ? 'Keep' : 'Mark for removal'; x.setAttribute('aria-label', `${x.title}: ${f.name}`);
  }
  const going = marked(g), n = g.files.length;
  s.querySelector('.free').textContent = `${n} ${g.match === 'exact' ? 'exact copies' : g.match === 'similar' ? 'copies' : 'versions'}${going.length ? `, frees ${bulk(going)}` : ''}${g.say ? `. ${g.say}.` : ''}`;
  s.querySelector('.caution').textContent = !losesQuality(g) ? (losesMore(g) ? 'One you’re removing shows more than the best copy' : '') : g.files.some((f) => !f.note && !out.has(f)) ? 'You’re keeping a smaller version' : 'You’re keeping only a changed version';
}
function tally() {
  const list = [...out];
  $('tray').hidden = !list.length || $('results').hidden;
  $('tray-text').textContent = `${many(list.length, 'file')} marked, ${bulk(list)}`; $('remove').textContent = `Move to ${bin()}`;
  drawPicks();
}
function drawPicks() {
  const now = visible.reduce((n, g) => n + marked(g).length, 0), would = {}, on = {};
  for (const p in PICKS) {
    const all = visible.map((g) => wanted(g, p)); would[p] = all.reduce((n, l) => n + l.length, 0);
    on[p] = now > 0 && would[p] === now && all.every((l) => l.every((f) => out.has(f)));
  }
  const offered = { exact: would.exact && would.exact < would.copies, copies: would.copies, changed: would.changed > would.copies };
  for (const b of $('picks').querySelectorAll('button')) {
    const p = b.dataset.pick; b.hidden = !offered[p]; b.title = PICKS[p][0]; b.setAttribute('aria-pressed', on[p]); b.querySelector('i').textContent = num(would[p]);
  }
  $('picks').hidden = !Object.values(offered).some(Boolean);
}
// Marks just these, among what's shown; clicking the one that's on takes the marks away.
$('picks').onclick = (e) => {
  const b = e.target.closest('button'); if (!b) return;
  const off = b.getAttribute('aria-pressed') === 'true';
  for (const g of visible) mark(g, off ? [] : wanted(g, b.dataset.pick));
  drawWhole(); tally();
};
$('clear').onclick = () => { out.clear(); for (const g of visible) paint(g); drawWhole(); tally(); };
$('filters').onclick = (e) => { if (e.target.dataset.show) { showing = e.target.dataset.show; refresh(); } };

// ---- one photo large, or two side by side ----
let vg = null, picked = [], diff = false, turn = 0;
function openViewer(g, f) {
  vg = g; picked = [f]; diff = false;
  $('v-strip').replaceChildren(...g.files.map((x) => { const b = el('button'); b.dataset.v = x.id; b.append(picture(x)); b.title = x.name; b.setAttribute('aria-label', x.name); b.onclick = () => pick(x); return b; }));
  drawViewer(); if (!$('viewer').open) $('viewer').showModal();
}
// The first click enlarges one, a second puts another beside it, and clicking one that's up takes it away again.
function pick(f) {
  if (!picked.includes(f)) picked = [picked[0], f]; else if (picked.length > 1) picked = picked.filter((x) => x !== f);
  drawViewer();
}
function step(by) {
  const last = picked[picked.length - 1], n = vg.files.length; let i = vg.files.indexOf(last);
  do i = (i + by + n) % n; while (picked.length > 1 && vg.files[i] === picked[0]);
  picked[picked.length - 1] = vg.files[i]; drawViewer();
}
// A video plays where its picture is. One the web view can't play (an old .avi, say) opens in the computer's own player.
function endFilm(pic) { const v = pic.querySelector('video'); if (!v) return; v.onerror = v.onloadeddata = null; v.pause(); v.removeAttribute('src'); v.load(); v.remove(); }
const endFilms = () => document.querySelectorAll('.pic').forEach(endFilm);
function play(pic, f) {
  const v = el('video'); v.controls = v.playsInline = true; v.dataset.film = f.id;
  v.muted = !!document.querySelector('.pic video');   // (two at once: only the first is heard)
  const cannot = () => { endFilm(pic); pic.querySelector('.play').hidden = false; ask('open', f.id); $('v-words').textContent = 'This kind of video can’t play here, so it’s opening in your own player.'; };
  v.onerror = cannot; v.onloadeddata = () => { if (!v.videoWidth) cannot(); };   // (sound, but no picture)
  v.src = `film/${f.id}?v=${scanNo}`; pic.append(v); pic.querySelector('.play').hidden = true; v.play().catch(() => {}); v.focus();
}
function side(img, cap, f) {
  const pic = img.parentElement, on = pic.querySelector('video'), b = pic.querySelector('.play');
  if (on && (diff || on.dataset.film !== f.id)) endFilm(pic);
  b.hidden = f.kind !== 'video' || diff || !!pic.querySelector('video'); b.onclick = () => play(pic, f);
  const src = `large/${f.id}?v=${scanNo}`; if (img.getAttribute('src') !== src) img.src = src;
  img.alt = f.name;
  const line = el('p', 'line', [facts(f), dated(f), placeOf(f.dir)].join(', ')); line.title = f.dir;
  const acts = el('div', 'acts'); acts.append(act(out.has(f) ? 'Keep' : 'Mark for removal', () => { toggle(f); drawViewer(); }), act(f.kind === 'video' ? 'Open in player' : 'Open', () => ask('open', f.id)));
  const what = f === best(vg) ? 'Best copy' : f.note || f.from;
  cap.replaceChildren(el('b', '', f.name), line); if (what) cap.append(el('p', 'line what', what)); cap.append(acts);
  cap.closest('figure').classList.toggle('out', out.has(f));
}
async function drawViewer() {
  const [a, b] = picked, mine = ++turn, same = b && a.variant === b.variant, able = b && !same && a.kind === b.kind;
  if (!b) endFilm($('vb').parentElement);
  $('second').hidden = !b; $('panes').classList.toggle('one', !b); side($('va'), $('ca'), a); if (b) side($('vb'), $('cb'), b);
  for (const t of $('v-strip').children) { const f = byId.get(t.dataset.v); t.setAttribute('aria-pressed', picked.includes(f)); t.classList.toggle('out', out.has(f)); }
  $('v-diff').hidden = !able; $('v-diff').setAttribute('aria-pressed', diff);
  $('v-words').textContent = !b ? 'Click another one below to compare them.' : same ? 'Identical, byte for byte.' : diff && able ? 'Comparing…' : '';
  if (!diff || !able) return;
  try {
    const d = await ask('differ', a.id, b.id); if (mine !== turn) return;
    $('v-words').textContent = d.words; $('vb').src = d.picture; $('vb').closest('figure').classList.remove('out');
  } catch (e) { if (mine === turn) $('v-words').textContent = e.message; }
}
$('v-diff').onclick = () => { diff = !diff; drawViewer(); };
$('v-close').onclick = () => $('viewer').close();
$('viewer').addEventListener('close', endFilms);
$('viewer').addEventListener('keydown', (e) => { if (e.target.tagName === 'VIDEO') return; if (e.key === 'ArrowLeft') step(-1); if (e.key === 'ArrowRight') step(1); if (e.key === 'd' && !$('v-diff').hidden) $('v-diff').click(); });
for (const p of document.querySelectorAll('.pic')) {   // press and hold to look closely at the same spot in both
  const aim = (e) => { const r = p.getBoundingClientRect(), o = `${((e.clientX - r.x) / r.width) * 100}% ${((e.clientY - r.y) / r.height) * 100}%`; for (const q of document.querySelectorAll('.pic img')) q.style.transformOrigin = o; };
  p.addEventListener('pointerdown', (e) => { if (e.target.closest('.play, video')) return; aim(e); p.setPointerCapture(e.pointerId); for (const q of document.querySelectorAll('.pic')) q.classList.add('zoom'); e.preventDefault(); });
  p.addEventListener('pointermove', (e) => { if (p.classList.contains('zoom')) aim(e); });
  for (const t of ['pointerup', 'pointercancel']) p.addEventListener(t, () => { for (const q of document.querySelectorAll('.pic')) q.classList.remove('zoom'); });
}

// ---- removing ----
$('remove').onclick = async () => {
  const list = [...out], worse = groups.filter(losesQuality).length, changed = list.filter((f) => f.note).length;
  $('confirm-title').textContent = `Move ${many(list.length, 'file')} to the ${bin()}?`;
  $('confirm-text').textContent = `Frees ${bulk(list)} once the ${bin()} is emptied. At least one from every group stays.${changed ? ` ${changed === list.length ? (changed === 1 ? 'It’s a changed version' : 'All are changed versions') : `${num(changed)} of the files ${changed === 1 ? 'is a changed version' : 'are changed versions'}`}, such as a crop, an edit or a clip.` : ''}`;
  $('confirm-warn').hidden = !worse; $('confirm-warn').textContent = worse ? `In ${many(worse, 'group')}, you’re removing the best version and keeping a smaller or changed one.` : '';
  $('confirm-yes').textContent = `Move to ${bin()}`; $('confirm-yes').disabled = $('confirm-no').disabled = false;
  const n = await ask('rescuable', list.map((f) => f.id));
  $('rescue-row').hidden = !n; $('rescue').checked = false;
  $('rescue-text').textContent = `Save the date or place first. ${n === 1 ? 'A photo you’re keeping lacks' : `${num(n)} photos you’re keeping lack`} one that only a marked copy has. ${n === 1 ? 'It gets' : 'They get'} it added, and the unchanged file goes to the ${bin()} too.`;
  $('confirm').showModal();
};
$('confirm-no').onclick = () => $('confirm').close();
$('confirm').addEventListener('cancel', (e) => { if ($('confirm-yes').disabled) e.preventDefault(); });
$('confirm-yes').onclick = async () => {
  $('confirm-yes').disabled = $('confirm-no').disabled = true;
  let r;
  try { r = await job(await ask('remove', [...out].map((f) => f.id), !$('rescue-row').hidden && $('rescue').checked), (p) => { $('confirm-yes').textContent = `Moving ${num(p.done)} of ${num(p.total)}`; }); }
  catch (e) { r = { moved: [], failed: [{ name: 'Doubles stopped before finishing', why: e.message }], freed: 0, rescued: 0 }; }
  $('confirm').close();
  const gone = new Set(r.moved);
  for (const g of groups) g.files = g.files.filter((f) => !gone.has(f.id));
  groups = groups.filter((g) => g.files.length > 1); out.clear(); index();
  whole = whole.filter((w) => w.ids.every((i) => byId.has(i)));
  $('done-title').textContent = r.moved.length ? `Moved ${many(r.moved.length, 'file')} to the ${bin()}` : 'Nothing was moved';
  $('done-text').textContent = (r.moved.length ? `Empty the ${bin()} to free ${size(r.freed)}.` : '') + (r.rescued ? ` ${many(r.rescued, 'photo')} got a date or place back.` : '');
  $('done-failed').replaceChildren(...r.failed.slice(0, 200).map((f) => { const li = el('li'); li.append(el('b', '', f.name), f.why); return li; }));
  $('done').showModal(); refresh();
};
$('done-ok').onclick = () => $('done').close();

// ---- updates ----
async function updates() {
  const u = await ask('update').catch(() => null);
  if (u) {
    $('update').hidden = !u.state; $('update').disabled = u.state === 'downloading';
    $('update').textContent = { downloading: 'Downloading update', ready: `Version ${u.newer} is ready. Restart to use it`, 'by-hand': `Version ${u.newer} is out. Download it` }[u.state] || '';
  }
  setTimeout(updates, 5e3);
}
$('update').onclick = () => ask('use_update');
updates();

setMode(mode);
ask('start_info').then((s) => { mac = s.platform === 'darwin'; usual = s.usual; folders = s.folders; setMode(MODES.includes(s.mode) ? s.mode : 'similar'); view = s.view; drawFolders(); });
