'use strict';
// Each displayed account has a fixed bearing. Range is the fullest window's used percentage.
{
 const panel = document.createElement('div');
 panel.className = 'flight-instruments';
 panel.setAttribute('aria-hidden', 'true');
 panel.innerHTML = `
 <div class="pfd"><b>PFD</b><span>LOAD</span>
 <svg viewBox="0 0 220 120" fill="none" stroke="currentColor">
  <g class="bank"><g class="bank-motion"><path fill="#06301a" stroke="none" d="M-30 -40H250V60H-30Z"/>
   <path d="M-30 60H250M78 30H142M94 45H126M94 75H126M78 90H142"/>
   <g stroke="none" fill="currentColor" font-size="9"><text x="60" y="33">20</text><text x="60" y="93">20</text><text x="77" y="48">10</text><text x="77" y="78">10</text></g>
  </g></g>
  <path stroke-width="2" stroke="#ffb347" d="M52 60H88L100 70L110 60H168"/>
  <path fill="#ffb347" stroke="none" d="M104 8H116L110 14Z"/>
  <path d="M110 0V7M92 3L94 9M74 9L78 16M59 19L63 24M128 3L126 9M146 9L142 16M161 19L157 24"/>
 </svg></div>
 <div class="nav-scope"><b>NAV</b><span>100%</span>
 <svg viewBox="0 0 220 120" fill="none" stroke="currentColor">
  <g transform="translate(110 60)">
   <g stroke="#207945"><circle r="54"/><circle r="36"/><circle r="18"/><path d="M-88 0H88M0 -56V56M-38 -38L38 38M-38 38L38 -38"/></g>
   <g class="radar-beam"><path fill="#5dff9555" stroke="none" d="M0 0L0 -54A54 54 0 0 1 48 -24Z"/><path stroke="#93ffb4" stroke-width="2.5" d="M0 0L48 -24"/></g>
   <g class="contacts" stroke="#ffb347"></g>
   <path d="M-6 4L0 -5L6 4L0 1Z" fill="currentColor" stroke="none"/>
  </g>
 </svg></div>
 <div class="flight-log"><b>EICAS</b><span>QUOTA USED</span><div></div></div>`;
 document.querySelector('.screen-head').after(panel);
 const providers = document.getElementById('providers');
 function plot() {
  if (document.documentElement.dataset.theme !== 'cockpit') return;
  const cards = [...providers.querySelectorAll('.provider-card')];
  const contacts = panel.querySelector('.contacts'), log = panel.querySelector('.flight-log div');
  log.replaceChildren(); contacts.replaceChildren();
  let peak = null;
  const points = [];
  for (const [i, card] of cards.entries()) {
   const pct = card.querySelector('.pct-num');
   const value = pct ? Number(pct.textContent) : null;
   const stale = card.dataset.stale === 'true';
   const entry = document.createElement('div');
   const label = document.createElement('em'), track = document.createElement('i'), number = document.createElement('strong');
   label.textContent = card.dataset.provider.slice(0, 3).toUpperCase();
   number.textContent = value === null ? '—' : (stale ? 'OLD ' : '') + value + '%';
   if (value !== null) {
    const angle = (i / cards.length * 360 - 55) * Math.PI / 180;
    const x = Math.cos(angle) * .54 * value, y = Math.sin(angle) * .54 * value;
    const dot = document.createElementNS('http://www.w3.org/2000/svg','circle');
    dot.setAttribute('cx',x); dot.setAttribute('cy',y); dot.setAttribute('r',3);
    dot.setAttribute('fill',stale ? '#03140b' : '#ffb347');
    contacts.append(dot); points.push(x+','+y);
    peak = Math.max(peak ?? 0,value);
    track.style.setProperty('--used',value+'%');
    track.style.color = 'var(--lvl-'+card.dataset.level+')';
   }
   entry.append(label,track,number); log.append(entry);
  }
  const line = document.createElementNS('http://www.w3.org/2000/svg','polyline');
  line.setAttribute('points',points.join(' ')); contacts.prepend(line);
  panel.querySelector('.bank').style.transform = 'rotate('+((50-(peak ?? 50))*.22)+'deg)';
 }
 new MutationObserver(plot).observe(providers,{childList:true});
 new MutationObserver(plot).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
 plot();
}
