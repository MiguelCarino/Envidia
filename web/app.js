// SPDX-License-Identifier: AGPL-3.0-or-later
// envidia.carino.systems, after butter.carino.systems' app.js. Each platform
// button opens that system's sheet: the commands to check by hand first, then
// Envidia itself; without JS it is a link to the manual. The reader's own system
// is marked. The chips open the sample report, what it checks and what it cannot
// prove. This page fetches nothing.
'use strict';

const chips = Array.from(document.querySelectorAll('#downloads .dl-btn'));
const install = document.getElementById('installDialog');
const sheets = {
  linux: document.getElementById('linuxDialog'),
  macos: document.getElementById('macDialog'),
  windows: document.getElementById('windowsDialog'),
};

// ---------------------------------------------------------------- which system is this?
function detectOS() {
  const s = ((navigator.userAgentData && navigator.userAgentData.platform)
    || navigator.platform || navigator.userAgent || '').toLowerCase();
  if (/android/i.test(navigator.userAgent || '') || s.includes('android')) return null;  // a phone: nothing to run
  if (/^win|windows/.test(s)) return 'windows';
  if (s.includes('linux') || s.includes('x11')) return 'linux';
  // an iPad asks for desktop pages as "MacIntel" too; it is the one with a touch screen
  if (s.startsWith('mac') && !(navigator.maxTouchPoints > 1)) return 'macos';
  return null;
}
const os = detectOS();
for (const c of chips) {
  if (c.dataset.platform === os) c.classList.add('recommended');
}

// ---------------------------------------------------------------- the sheets
// Closing a sheet (Escape, ✕ or the backdrop) puts focus back on what opened it.
function wire(opener, dialog) {
  opener.addEventListener('click', (e) => {
    e.preventDefault();  // the href is the no-JS path
    if (!dialog.open) dialog.showModal();
  });
  dialog.addEventListener('close', () => opener.focus());
}

chips.forEach((c) => wire(c, sheets[c.dataset.platform]));
wire(document.getElementById('installBtn'), install);
for (const chip of document.querySelectorAll('.info-chips [data-dialog]')) {
  wire(chip, document.getElementById(chip.dataset.dialog));
}
for (const d of document.querySelectorAll('dialog.modal')) {
  d.addEventListener('click', (e) => { if (e.target === d) d.close(); });  // the backdrop
}

// ---------------------------------------------------------------- the sample report
const suspects = Array.from(document.querySelectorAll('#suspects button'));
function show(button) {
  for (const b of suspects) {
    const on = b === button;
    b.setAttribute('aria-checked', String(on));
    b.tabIndex = on ? 0 : -1;
    document.getElementById(b.dataset.report).hidden = !on;
  }
}
suspects.forEach((b, k) => {
  b.addEventListener('click', () => show(b));
  b.addEventListener('keydown', (e) => {  // radiogroup: arrows move between them
    const step = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    const next = suspects[(k + step + suspects.length) % suspects.length];
    next.focus();
    show(next);
    e.preventDefault();
  });
});
show(suspects[0]);

// ---------------------------------------------------------------- copy
async function copyFrom(button, source) {
  const text = document.getElementById(source).textContent;
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    button.after(ta);  // inside the open dialog, or it cannot take focus
    ta.select();
    document.execCommand('copy');
    ta.remove();
  }
  button.textContent = 'Copied';
  button.classList.add('done');
  setTimeout(() => { button.textContent = 'Copy'; button.classList.remove('done'); }, 1600);
}
for (const b of document.querySelectorAll('[data-copy]')) {
  b.addEventListener('click', () => copyFrom(b, b.dataset.copy));
}

// ---------------------------------------------------------------- one screen, no scroll
// The page is one screen. Where it is taller than the window (a short laptop
// screen, a phone), the hero is zoomed down just enough to fit, never below 60%.
function fitScreen() {
  const wrap = document.querySelector('.hero > .wrap');
  wrap.style.zoom = '';
  const fits = () => document.documentElement.scrollHeight <= window.innerHeight;
  if (fits()) return;
  // Text rewraps as it shrinks, so the height is not linear in the zoom: search for
  // the largest zoom that fits rather than computing one.
  let lo = 0.6, hi = 1;
  for (let k = 0; k < 7; k++) {
    const mid = (lo + hi) / 2;
    wrap.style.zoom = String(mid);
    if (fits()) lo = mid; else hi = mid;
  }
  wrap.style.zoom = String(lo);
}
fitScreen();
window.addEventListener('resize', fitScreen);
if (document.fonts) document.fonts.ready.then(fitScreen);
