// Compact status studies, redrawn for the radar's controls. Motion reference: Benji (@benjix).
// Only the decorative SVG changes. The control owns its label, live region and disabled state.
const NS = 'http://www.w3.org/2000/svg';
const flashes = new WeakMap();

function shape(tag, attrs, name) {
  const node = document.createElementNS(NS, tag);
  for (const [key,value] of Object.entries(attrs)) node.setAttribute(key,String(value));
  if (name) node.setAttribute('class','rm-'+name);
  return node;
}
function dot(cx,cy,r,name,opacity=1) {
  return shape('circle',{cx,cy,r,fill:'currentColor',stroke:'none',opacity},name);
}
function ring(cx=12,cy=12,r=9,name,opacity=1) {
  return shape('circle',{cx,cy,r,opacity,pathLength:100},name);
}
function line(d,name,opacity=1) {
  return shape('path',{d,opacity,pathLength:100},name);
}
function pages(fold) {
  return [
    line('M7 16H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v2',fold?'fold-back':null),
    shape('rect',{x:8,y:8,width:13,height:13,rx:2.4},fold?'fold-front':null),
  ];
}
function check() {
  return [ring(12,12,9,'seal'),line('m7.5 12.2 3 3.1 6.1-6.5','tick')];
}
function pan(x,name) {
  const g = shape('g',{},name);
  g.append(dot(x,11,2.05),line('M'+(x-4.2)+' 13.4q4.2 4.7 8.4 0',null,.87));
  return g;
}
const icons = {
  thinking: () => [ring(12,12,9,'breathe'),dot(12,12,3,'heart')],
  searching() {
    const dots = [];
    for (const y of [6,12,18]) {
      for (const x of [4.5,9.5,14.5,19.5]) dots.push(dot(x,y,1.16,null,.36));
    }
    return [...dots,ring(14.5,12,3.5,'lock'),dot(14.5,12,1.95,'seek')];
  },
  reading: () => [
    line('M3 5h5m4 0h3m4 0h2','read-top'),
    line('M3 12h8m4 0h6',null,.32),line('M3 12h8m4 0h6','read-line'),
    line('M3 19h3m4 0h6m4 0h1','read-tail',.32),dot(19,8.5,1.5,'read-point'),
  ],
  filtering: () => [
    line('M3 7l9 9','gate-left',.87),line('M21 7l-9 9','gate-right',.87),
    dot(7.3,6,1.1,null,.44),dot(9.2,8.2,.94,null,.52),dot(13,4.7,2.2,'sift'),
  ],
  comparing: () => [pan(6,'pan-left'),pan(18,'pan-right')],
  saving: () => [
    line('M8 7H7a3 3 0 0 0-3 3v8a3 3 0 0 0 3 3h10a3 3 0 0 0 3-3v-8a3 3 0 0 0-3-3h-1','tray'),
    line('M8 7h8','lid',0),dot(12,3.4,2.18,'drop'),
  ],
  updating: () => {
    const rail = ring(12,12,8.25,'rail',.43);
    rail.setAttribute('stroke-dasharray','3 7');
    return [rail,ring(12,12,8.25,'fill-ring'),dot(12,3.75,2.15,'orbit')];
  },
  syncing: () => [
    line('M4 7.5h16M4 16.5h16',null,.54),dot(5,7.5,2.65,'sync-out'),dot(19,16.5,2.65,'sync-in'),
  ],
  checking: () => [ring(12,12,9,null,.24),ring(12,12,9,'sweep'),dot(12,12,2.5,'heart')],
  waiting: () => [
    ring(6.5,12,4.9),dot(6.5,12,1.88),
    line('M14 8q2 4 0 8','wave-a'),line('M16.8 5.7q3.6 6.3 0 12.6','wave-b',.7),
    line('M19.7 3.7q5 8.3 0 16.6','wave-c',.4),
  ],
  copy: () => pages(false),
  copied: () => [...pages(true),...check()],
  done: check,
  paused: () => [ring(),line('M9.5 8.5v7m5-7v7')],
  error: () => [ring(),line('M12 7.4v5.4'),dot(12,16.5,1.18)],
};

function mount(host,kind,replay=false) {
  const first = host.firstElementChild;
  const icon = first?.matches('svg.radar-motion') ? first : null;
  if (!Object.hasOwn(icons,kind)) {
    icon?.remove();
    host.classList.remove('has-motion');
    return null;
  }
  host.classList.add('has-motion');
  if (!replay && icon?.dataset.motion===kind) return icon;
  const svg = shape('svg',{viewBox:'0 0 24 24',width:20,height:20,fill:'none',stroke:'currentColor',
    'stroke-width':1.85,'stroke-linecap':'round','stroke-linejoin':'round',
    'aria-hidden':'true',focusable:'false',class:'radar-motion','data-motion':kind});
  svg.append(...icons[kind]());
  if (icon) icon.replaceWith(svg);
  else host.prepend(svg);
  return svg;
}

function cancel(host) {
  const flash = flashes.get(host);
  if (flash) {
    clearTimeout(flash.timer);
    flashes.delete(host);
  }
  return flash;
}

export function setMotion(host,kind) {
  if (!host) return null;
  const flash = flashes.get(host);
  // Polls may reassert a control's idle icon while its short success cue is playing.
  if (kind && flash?.base===kind && flash.svg===host.firstElementChild) return flash.svg;
  cancel(host);
  return mount(host,kind);
}

export function flashMotion(host,kind='done',duration=1600) {
  if (!host || !Object.hasOwn(icons,kind)) return null;
  const previous = cancel(host);
  const first = host.firstElementChild;
  const base = previous && first===previous.svg ? previous.base :
    first?.matches('svg.radar-motion') ? first.dataset.motion : null;
  const svg = mount(host,kind,true);
  const flash = {base,svg};
  flashes.set(host,flash);
  flash.timer = setTimeout(() => {
    if (flashes.get(host)!==flash) return;
    flashes.delete(host);
    if (host.firstElementChild===svg) mount(host,base);
  },duration);
  return svg;
}
