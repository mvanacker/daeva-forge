// Item tooltips with the game's own text, on every page: names marked data-tip="<item id>" and links to item pages.
// Data: info.json (fetch_info.py, from NC's item API) and icons/. Mouse: hover. Touch: press and hold. Styles: #tip in index.html.
(() => {
  const BASE = new URL('.', document.currentScript.src).href;
  const GRADE_VAR = {Common: 'common', Rare: 'rare', Epic: 'epic', Legend: 'epic', Unique: 'unique', Heroic: 'heroic', Mythic: 'legend', Ancient: 'legend'};
  const GRADE_NAME = {Legend: 'Legendary'};
  const TARGET = '[data-tip], a[href*="/item/"]';
  const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const slugOf = n => n.toLowerCase().replace(/['’]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  let INFO = null, BY_SLUG = {}, LOAD = null, EL = null, AT = null, T = 0, HOLD = false;
  const load = () => LOAD ??= fetch(BASE + 'info.json').then(r => r.ok ? r.json() : {}).catch(() => ({})).then(j => {
    INFO = j;
    for(const [k, v] of Object.entries(j)) if(v.n) BY_SLUG[slugOf(v.n)] ??= k;
  });
  // guaranteed (Bound) recipes use the item's id + 1e9; links are matched by the page's slug
  const keyOf = el => el.dataset.tip ? String(+el.dataset.tip % 1e9)
    : BY_SLUG[decodeURIComponent(new URL(el.href, location.href).pathname.replace(/\.html$/, '').split('/').pop())];
  function html(i){
    const grade = i.g || 'Common';
    const kind = [GRADE_NAME[grade] || grade, i.c].filter(Boolean).join(' ');
    const facts = [i.k ? i.k.join(', ') : '', i.r || '', i.l && i.s ? 'Lv ' + i.l : ''].filter(Boolean).join(' · ');
    return `<div class="th" style="--gc:var(--g-${GRADE_VAR[grade] || 'common'})"><div class="ic">${i.m ? `<img src="${BASE}icons/${esc(i.m)}.webp" alt="" width="46" height="46">` : ''}</div>`
      + `<div><div class="tn">${esc(i.n || '')}</div><div class="tc">${esc(kind)}${facts ? ' · ' + esc(facts) : ''}</div></div></div>`
      + `<div class="tb">${i.s ? `<dl class="ts">${i.s.map(([a, v]) => `<dt>${esc(a)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>` : ''}`
      + `${i.d ? `<p class="td">${esc(i.d)}</p>` : ''}${i.o ? `<p class="to">Obtained from: ${esc(i.o.join(', '))}</p>` : ''}</div>`;
  }
  function place(el){
    const a = el.getBoundingClientRect(), t = EL.getBoundingClientRect(), m = 8;
    const x = Math.min(Math.max(m, a.left), innerWidth - t.width - m);
    let y = a.bottom + 6;
    if(y + t.height > innerHeight - m) y = a.top - t.height - 6 >= m ? a.top - t.height - 6 : Math.max(m, innerHeight - t.height - m);
    EL.style.left = x + 'px'; EL.style.top = y + 'px';
  }
  async function show(el){
    AT = el; await load();
    const i = INFO[keyOf(el)];
    if(AT !== el || !el.isConnected || !i) return;
    if(!EL){ EL = document.body.appendChild(document.createElement('div')); EL.id = 'tip'; EL.setAttribute('role', 'tooltip') }
    EL.innerHTML = html(i); EL.hidden = false; place(el);
    requestAnimationFrame(() => AT === el && EL.classList.add('on'));
  }
  function hide(){ clearTimeout(T); AT = null; if(EL){ EL.classList.remove('on'); EL.hidden = true } }
  const target = ev => ev.target.closest && ev.target.closest(TARGET);
  document.addEventListener('pointerover', ev => {
    if(ev.pointerType !== 'mouse') return;
    const el = target(ev);
    if(el === AT) return;
    clearTimeout(T); if(!el){ if(AT) hide(); return }
    load(); T = setTimeout(() => show(el), AT ? 0 : 220);
  });
  document.addEventListener('pointerdown', ev => {
    hide(); HOLD = false; if(ev.pointerType === 'mouse') return;
    const el = target(ev); if(!el) return;
    load(); const x = ev.clientX, y = ev.clientY;
    T = setTimeout(() => { HOLD = true; show(el) }, 450);
    const off = () => { clearTimeout(T); removeEventListener('pointerup', off); removeEventListener('pointercancel', off); removeEventListener('pointermove', mv) };
    const mv = e => { if(Math.hypot(e.clientX - x, e.clientY - y) > 10) off() };
    addEventListener('pointerup', off); addEventListener('pointercancel', off); addEventListener('pointermove', mv);
  });
  // a hold that opened a tooltip isn't also a tap (which would follow the link, or open or fold a row)
  document.addEventListener('click', ev => { if(HOLD){ HOLD = false; ev.stopPropagation(); ev.preventDefault() } }, true);
  document.addEventListener('contextmenu', ev => { if(HOLD || (target(ev) && matchMedia('(pointer:coarse)').matches)) ev.preventDefault() });
  addEventListener('scroll', () => AT && hide(), {passive: true});
  addEventListener('keydown', ev => ev.key === 'Escape' && hide());
})();
