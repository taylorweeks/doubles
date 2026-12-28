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
let mac = false, usual = [], folders = [], groups = [], scanNo = 0;
let kind = 'all', match = 'all', visible = [], drawn = 0;
const out = new Set();              // ids marked for removal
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
const clock = (s) => { s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = String(s % 60).padStart(2, '0'); return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}`; };
const bin = () => (mac ? 'Trash' : 'Recycle Bin');
const finder = () => (mac ? 'Finder' : 'folder');
const base = (p) => p.split(/[\\/]/).filter(Boolean).pop() || p;
// "Pictures / Old backup" says more than the start of a long path. The full path is in the tooltip.
function placeOf(dir) {
  const root = folders.filter((r) => dir === r || dir.startsWith(r.replace(/[\\/]$/, '') + dir[r.replace(/[\\/]$/, '').length])).sort((a, b) => a.length - b.length)[0];
  if (!root) return dir;
  const rest = dir.slice(root.length).split(/[\\/]/).filter(Boolean), all = [base(root), ...rest];
  return all.length > 4 ? [all[0], '…', ...all.slice(-2)].join(' / ') : all.join(' / ');
}
const show = (id) => { for (const s of document.querySelectorAll('.screen')) s.hidden = s.id !== id; scrollTo(0, 0); };
const say = (text, bad) => { $('start-note').textContent = text; $('start-note').classList.toggle('bad', !!bad); };

// ---- start ----
function drawFolders() {
  $('folders').replaceChildren(...folders.map((p) => {
    const li = el('li'), s = el('span'); s.append(el('b', '', base(p)), el('small', '', p)); s.title = p;
    const x = el('button', '', 'Remove'); x.setAttribute('aria-label', `Remove ${base(p)} from the list`);
    x.onclick = () => { folders = folders.filter((f) => f !== p); drawFolders(); };
    li.append(s, x); return li;
  }));
  $('usual').replaceChildren(...usual.filter((u) => !folders.includes(u.path)).map((u) => { const b = el('button', 'btn', `Add ${u.label}`); b.onclick = () => addFolders([u.path]); return b; }));
  $('scan').disabled = !folders.length;
}
async function addFolders(list) {
  const ok = await ask('check_folders', list);
  if (list.length && !ok.length) say('Only folders can be added, not single files.', true); else say('Nothing is removed until you’ve looked at it and said so.');
  folders = [...new Set([...folders, ...ok])]; drawFolders();
}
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
  sound: ['Listening to your videos', (p) => `${num(p.done)} of ${many(p.total, 'video')}`],
  rhythm: ['Watching your videos', (p) => `${num(p.done)} of ${many(p.total, 'video')}`],
  clips: ['Looking for clips from longer videos', (p) => `${num(p.done)} of ${num(p.total)} possible matches checked`],
  stills: ['Looking for photos taken from videos', (p) => `${num(p.done)} of ${many(p.total, 'photo')}`],
  comparing: ['Matching look-alikes', (p) => `${num(p.done)} of ${num(p.total)} compared`],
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
    const r = await job(await ask('scan', folders, document.querySelector('[name=mode]:checked').value), progress);
    if (!r) { say('Scan cancelled. Files already checked will go faster next time.'); return show('start'); }
    openResults(r);
  } catch (e) { say(e.message, true); show('start'); }
};
$('cancel').onclick = () => { $('cancel').disabled = true; $('phase').textContent = 'Stopping'; ask('cancel'); };
$('again').onclick = () => { say('Nothing is removed until you’ve looked at it and said so.'); show('start'); };

// ---- results ----
function openResults(r) {
  groups = r.groups; scanNo++; out.clear(); byId.clear(); kind = match = 'all';
  for (const g of groups) for (const f of g.files) { f.group = g; byId.set(f.id, f); }
  // Byte-for-byte copies are safe to mark straight away. Look-alikes wait for a person to look.
  for (const g of groups) { const seen = new Set(); for (const f of g.files) seen.has(f.variant) ? out.add(f.id) : seen.add(f.variant); }
  notices(r); show('results'); refresh();
}
function notices(r) {
  const s = r.skipped, list = [];
  if (s.unreadableFolders.length) list.push(`${many(s.unreadableFolders.length, 'folder')} couldn’t be opened, including “${base(s.unreadableFolders[0])}”.` + (mac ? ' To include them, allow Doubles under System Settings, Privacy & Security, Files and Folders, then scan again.' : ' You may not have permission to view them.'));
  if (s.cloud) list.push(`${many(s.cloud, 'file')} ${s.cloud === 1 ? 'is' : 'are'} stored only online (iCloud or OneDrive) and ${s.cloud === 1 ? 'was' : 'were'} skipped, because checking would download ${s.cloud === 1 ? 'it' : 'them'}. Download ${s.cloud === 1 ? 'it' : 'them'} first to include ${s.cloud === 1 ? 'it' : 'them'}.`);
  if (s.libraries.length) list.push(`“${base(s.libraries[0])}”${s.libraries.length > 1 ? ` and ${many(s.libraries.length - 1, 'other library', 'other libraries')}` : ''} skipped. Removing files from inside a photo library can damage it. ${mac ? 'In the Photos app, use Utilities, Duplicates instead.' : 'Use the app it belongs to instead.'}`);
  if (s.unreadable) list.push(`${many(s.unreadable, 'file')} couldn’t be read and may be damaged. ${s.unreadable === 1 ? 'It was' : 'They were'} left alone.`);
  $('notices').replaceChildren(...list.map((t) => el('p', 'notice', t)));
  $('notices').dataset.checked = `${many(r.totals.photos, 'photo')} and ${many(r.totals.videos, 'video')}`;
}
// A crop, a clip or an edit isn't a spare copy: it's shown, but only ever marked by hand. `extras` are the plain ones.
const extras = (g) => { const best = g.files.find((f) => !f.note) || g.files[0]; return g.files.filter((f) => f !== best && !f.note); };
const inView = (g) => (kind === 'all' || g.kind === kind) && (match === 'all' || g.match === match);
function refresh() {
  visible = groups.filter(inView); drawn = 0; $('list').replaceChildren();
  const spare = groups.flatMap(extras), extra = spare.length, bytes = spare.reduce((n, f) => n + f.size, 0), changed = groups.reduce((n, g) => n + g.files.filter((f) => f.note).length, 0);
  $('sum').textContent = extra ? `${many(extra, 'extra copy', 'extra copies')} taking up ${size(bytes)}` : groups.length ? 'No plain copies left' : 'No duplicates found';
  $('sum-sub').textContent = `Checked ${$('notices').dataset.checked}.` + (changed ? ` ${many(changed, 'changed version')} found too, for you to decide on.` : '') + (groups.length ? ' Click a picture to mark it for removal or keep it.' : '');
  $('filters').hidden = $('tray').hidden = !groups.length;
  for (const b of $('filters').querySelectorAll('[data-kind]')) b.setAttribute('aria-pressed', b.dataset.kind === kind);
  for (const b of $('filters').querySelectorAll('[data-match]')) b.setAttribute('aria-pressed', b.dataset.match === match);
  if (!visible.length) {
    const e = el('div', 'empty');
    if (groups.length) e.append(el('h2', '', 'Nothing here with these filters'), el('p', '', 'Choose All and All matches to see everything.'));
    else e.append(el('h2', '', 'Every file in those folders is one of a kind'), el('p', '', 'You can check other folders, or an external drive.'));
    $('list').append(e);
  }
  drawMore(); tally();
}
function drawMore() {
  const next = visible.slice(drawn, drawn + 30); drawn += next.length;
  $('list').append(...next.map(drawGroup));
}
new IntersectionObserver((e) => { if (e[0].isIntersecting && !$('results').hidden && drawn < visible.length) drawMore(); }, { rootMargin: '1200px' }).observe($('more'));

const pixels = (f) => f.w * f.h;
function facts(f, g) {
  const p = el('p', 'facts'), best = Math.max(...g.files.map(pixels)), varied = g.files.some((x) => pixels(x) !== best);
  if (f.w) p.append(el(varied && pixels(f) === best ? 'b' : 'span', '', `${f.w} × ${f.h}`), ',  ');
  p.append(`${size(f.size)},  ${f.ext.toUpperCase()}`);
  const when = f.taken ? new Date(f.taken).toLocaleDateString(undefined, { timeZone: f.kind === 'photo' ? 'UTC' : undefined }) : new Date(f.date).toLocaleDateString();
  p.append(`,  ${when}`); p.title = p.textContent;
  return p;
}
function nameLine(n) {   // keep the end of long names visible, since that is where copies differ
  const p = el('p', 'name'), cut = n.length > 24 ? n.length - 9 : n.length; p.title = n;
  p.append(el('span', '', n.slice(0, cut))); if (cut < n.length) p.append(el('span', 'tail', n.slice(cut)));
  return p;
}
function drawGroup(g) {
  const s = el('section', 'group'), h = el('header'); s.dataset.g = g.id;
  h.append(el('h2', '', g.match === 'exact' ? `${g.files.length} exact copies` : g.match === 'similar' ? `${g.files.length} look-alikes` : `${g.files.length} versions`), el('p', 'free'), el('p', 'caution'));
  const mark = el('button', 'btn', 'Keep only the best'), keep = el('button', 'btn', 'Keep all');
  mark.onclick = () => { g.files.forEach((f) => out.delete(f.id)); extras(g).forEach((f) => out.add(f.id)); paint(g); tally(); };
  mark.hidden = !extras(g).length;
  keep.onclick = () => { g.files.forEach((f) => out.delete(f.id)); paint(g); tally(); };
  h.append(mark, keep);
  const strip = el('div', 'strip');
  g.files.forEach((f, i) => {
    const d = el('div', 'shot'); d.dataset.f = f.id;
    const b = el('button', 'frame'), img = el('img'); img.loading = 'lazy'; img.alt = ''; img.src = `small/${f.id}?v=${scanNo}`;
    img.onerror = () => img.replaceWith('No preview');
    b.append(img); if (f.kind === 'video' && f.dur) b.append(el('span', 'len', clock(f.dur)));
    b.insertAdjacentHTML('beforeend', '<svg aria-hidden="true"><use href="#cross"/></svg>');
    b.onclick = () => toggle(f);
    const where = el('p', 'where', placeOf(f.dir)); where.title = f.dir;
    const acts = el('div', 'acts'), st = el('button', 'state'), cmp = el('button', '', 'Compare'), loc = el('button', '', `Show in ${finder()}`);
    st.onclick = () => toggle(f); cmp.onclick = () => openViewer(g, i || 1); loc.onclick = () => ask('reveal', f.id);
    acts.append(st, cmp, loc); d.append(b, nameLine(f.name), where, facts(f, g)); if (f.note) d.append(el('p', 'note', f.note)); d.append(acts); strip.append(d);
  });
  s.append(h, strip); paint(g, s); return s;
}
function toggle(f) {
  if (out.has(f.id)) out.delete(f.id);
  else {
    const left = f.group.files.filter((x) => !out.has(x.id));
    // Marking the last one kept would lose the picture, so keep the best of the others in its place.
    if (left.length === 1) { const other = f.group.files.find((x) => x !== f); out.delete(other.id); }
    out.add(f.id);
  }
  paint(f.group); tally();
}
// Only a smaller copy, or only a part or a changed version, is left of something better.
const honest = (g) => g.files.filter((f) => !f.note.startsWith('Enlarged'));
const losesQuality = (g) => {
  const kept = g.files.filter((f) => !out.has(f.id)), whole = g.files.filter((f) => !f.note);
  if (kept.length === g.files.length) return false;
  return (whole.length > 0 && !kept.some((f) => !f.note)) || Math.max(...kept.map(pixels)) < 0.98 * Math.max(...honest(g).filter((f) => f.kind === kept[0].kind).map(pixels));
};
function paint(g, s = document.querySelector(`[data-g="${g.id}"]`)) {
  if (!s) return;
  for (const f of g.files) {
    const d = s.querySelector(`[data-f="${f.id}"]`), o = out.has(f.id); d.classList.toggle('out', o);
    d.querySelector('.state').textContent = o ? 'Remove' : 'Keep';
    const b = d.querySelector('.frame'); b.setAttribute('aria-pressed', o); b.setAttribute('aria-label', `${f.name}: ${o ? 'marked for removal' : 'keeping'}`);
  }
  const free = g.files.filter((f) => out.has(f.id)).reduce((n, f) => n + f.size, 0);
  s.querySelector('.free').textContent = free ? `Frees ${size(free)}` : 'Keeping all';
  s.querySelector('.caution').textContent = losesQuality(g) ? g.match === 'related' && !g.files.some((f) => !f.note && !out.has(f.id)) ? 'You’re keeping only a changed version' : 'You’re keeping a smaller version' : '';
}
const hasExtras = (g) => extras(g).some((f) => !out.has(f.id));
function tally() {
  const list = [...out].map((id) => byId.get(id)), bytes = list.reduce((n, f) => n + f.size, 0);
  $('tray-text').textContent = list.length ? `${many(list.length, 'file')} marked, ${size(bytes)}` : 'Nothing marked for removal';
  $('remove').textContent = `Move to ${bin()}`; $('remove').disabled = !list.length; $('clear').disabled = !list.length;
  const loose = visible.filter(hasExtras).length;
  $('mark-extras').hidden = !loose; $('mark-extras').textContent = `Keep only the best in ${loose === 1 ? 'the last group' : `${num(loose)} more groups`}`;
}
$('mark-extras').onclick = () => { for (const g of visible) if (hasExtras(g)) { out.delete((g.files.find((f) => !f.note) || g.files[0]).id); extras(g).forEach((f) => out.add(f.id)); paint(g); } tally(); };
$('clear').onclick = () => { out.clear(); for (const g of visible) paint(g); tally(); };
$('filters').addEventListener('click', (e) => { const d = e.target.dataset; if (d.kind) kind = d.kind; else if (d.match) match = d.match; else return; refresh(); });

// ---- compare ----
let vg = null, vi = 1;
function openViewer(g, i) { vg = g; vi = i; drawViewer(); if (!$('viewer').open) $('viewer').showModal(); }
function side(img, cap, f, title) {
  img.src = `large/${f.id}?v=${scanNo}`; img.alt = f.name; cap.replaceChildren();
  const b = el('button', 'btn', out.has(f.id) ? 'Keep this copy' : 'Mark for removal'); b.onclick = () => { toggle(f); drawViewer(); };
  const o = el('button', 'btn', f.kind === 'video' ? 'Play in your video app' : 'Open'); o.onclick = () => ask('open', f.id);
  cap.append(el('b', '', `${title}: ${f.name}`), facts(f, vg), el('p', '', f.note ? `${f.note}. ${f.dir}` : f.dir), b, ' ', o);
}
function drawViewer() {
  side($('va'), $('ca'), vg.files[0], 'Best copy'); side($('vb'), $('cb'), vg.files[vi], vg.files[vi].variant === vg.files[0].variant ? 'Exact copy' : vg.files[vi].note ? 'Changed version' : 'Look-alike');
  for (const [i, f] of [vg.files[0], vg.files[vi]].entries()) document.querySelectorAll('.view-panes figure')[i].classList.toggle('out', out.has(f.id));
  $('v-pos').textContent = `${vi} of ${vg.files.length - 1}`; $('v-prev').disabled = vi <= 1; $('v-next').disabled = vi >= vg.files.length - 1;
}
$('v-prev').onclick = () => { if (vi > 1) { vi--; drawViewer(); } };
$('v-next').onclick = () => { if (vi < vg.files.length - 1) { vi++; drawViewer(); } };
$('v-close').onclick = () => $('viewer').close();
$('viewer').addEventListener('keydown', (e) => { if (e.key === 'ArrowLeft') $('v-prev').click(); if (e.key === 'ArrowRight') $('v-next').click(); });
for (const p of document.querySelectorAll('.pic')) {   // press and hold to look closely at the same spot in both
  const aim = (e) => { const r = p.getBoundingClientRect(), o = `${((e.clientX - r.x) / r.width) * 100}% ${((e.clientY - r.y) / r.height) * 100}%`; for (const q of document.querySelectorAll('.pic img')) q.style.transformOrigin = o; };
  p.addEventListener('pointerdown', (e) => { aim(e); p.setPointerCapture(e.pointerId); for (const q of document.querySelectorAll('.pic')) q.classList.add('zoom'); e.preventDefault(); });
  p.addEventListener('pointermove', (e) => { if (p.classList.contains('zoom')) aim(e); });
  for (const t of ['pointerup', 'pointercancel']) p.addEventListener(t, () => { for (const q of document.querySelectorAll('.pic')) q.classList.remove('zoom'); });
}

// ---- removing ----
$('remove').onclick = () => {
  const list = [...out].map((id) => byId.get(id)), bytes = list.reduce((n, f) => n + f.size, 0), worse = groups.filter(losesQuality).length;
  $('confirm-title').textContent = `Move ${many(list.length, 'file')} to the ${bin()}?`;
  $('confirm-text').textContent = `This frees ${size(bytes)} once the ${bin()} is emptied. At least one copy from every group stays where it is, and you can restore anything from the ${bin()} until then.`;
  $('confirm-warn').hidden = !worse; $('confirm-warn').textContent = worse ? `In ${many(worse, 'group')}, you’re removing the best version and keeping a smaller or changed one.` : '';
  $('confirm-yes').textContent = `Move to ${bin()}`; $('confirm-yes').disabled = $('confirm-no').disabled = false; $('confirm').showModal();
};
$('confirm-no').onclick = () => $('confirm').close();
$('confirm').addEventListener('cancel', (e) => { if ($('confirm-yes').disabled) e.preventDefault(); });
$('confirm-yes').onclick = async () => {
  $('confirm-yes').disabled = $('confirm-no').disabled = true;
  let r;
  try { r = await job(await ask('remove', [...out]), (p) => { $('confirm-yes').textContent = `Moving ${num(p.done)} of ${num(p.total)}`; }); }
  catch (e) { r = { moved: [], failed: [{ name: 'Doubles stopped before finishing', why: e.message }], freed: 0 }; }
  $('confirm').close();
  const gone = new Set(r.moved);
  for (const g of groups) g.files = g.files.filter((f) => !gone.has(f.id));
  groups = groups.filter((g) => g.files.length > 1);
  out.clear(); byId.clear(); for (const g of groups) for (const f of g.files) byId.set(f.id, f);
  $('done-title').textContent = r.moved.length ? `Moved ${many(r.moved.length, 'file')} to the ${bin()}` : 'Nothing was moved';
  $('done-text').textContent = r.moved.length ? `Empty the ${bin()} to free ${size(r.freed)}.` : '';
  $('done-failed').replaceChildren(...r.failed.slice(0, 200).map((f) => { const li = el('li'); li.append(el('b', '', f.name), f.why); return li; }));
  $('done').showModal(); refresh();
};
$('done-ok').onclick = () => $('done').close();

ask('start_info').then((s) => {
  mac = s.platform === 'darwin'; usual = s.usual; folders = s.folders;
  document.querySelector(`[name=mode][value=${s.mode}]`).checked = true;
  drawFolders();
});
