const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const mix = (from, to, amount) => from + (to - from) * amount;
const smooth = (value) => value * value * (3 - 2 * value);

const SCREEN_RATIO = 1440 / 900;
// Ekranın öne gelip düzleşmesi, pencere yüksekliğinin bu kadarı kaydırılınca biter.
const FOCUS_SCROLL = 0.85;
const FLOW_FOCUS_SCROLL = 0.3;const AUTO_STEP_MS = 4200;
const FOLLOW_SPEED = 4.5;
const DRAG_START_PX = 6;
const DRAG_ADVANCE_PX = 60;
const REST = 0.0005;

const calm = matchMedia('(prefers-reduced-motion: reduce)');
// styles.css içindeki aynı koşulla birlikte değişmeli.
const flowing = matchMedia('(max-width: 700px), (max-height: 520px)');
function setUpNavigation() {
  const nav = document.querySelector('.nav');
  const hero = document.querySelector('.hero');
  const watcher = new IntersectionObserver(
    ([entry]) => nav.classList.toggle('settled', !entry.isIntersecting),
    { rootMargin: '-72px 0px 0px 0px' },
  );
  watcher.observe(hero);

  const menu = nav.querySelector('.menu');
  menu.addEventListener('click', ({ target }) => { if (target.closest('a')) menu.open = false; });
  menu.addEventListener('keydown', ({ key }) => {
    if (key !== 'Escape' || !menu.open) return;
    menu.open = false;
    menu.querySelector('summary').focus();
  });
  document.addEventListener('pointerdown', ({ target }) => { if (!menu.contains(target)) menu.open = false; });}

function setUpHero() {
  const hero = document.querySelector('.hero');
  const stage = hero.querySelector('.stage');
  const copy = hero.querySelector('.hero-copy');
  const carousel = hero.querySelector('.carousel');
  const deck = hero.querySelector('.deck');
  const captions = [...deck.querySelectorAll('.captions p')];
  const live = deck.querySelector('.captions');
  const slides = [...hero.querySelectorAll('.slide')];
  const toggle = deck.querySelector('[data-action=toggle]');
  const count = slides.length;

  let size = {};
  let position = 0;
  let target = 0;
  let focus = 0;
  let paused = calm.matches;
  let hovered = false;
  let visible = true;
  let drag = null;
  let nextStep = performance.now() + AUTO_STEP_MS;
  let lastFrame = 0;
  let frame = 0;

  function measure() {
    const width = stage.clientWidth;
    const height = stage.clientHeight;
    const navigation = document.querySelector('.nav').offsetHeight;
    const copyBottom = copy.offsetTop + copy.offsetHeight;
    const floor = height - deck.offsetHeight;
    const gap = Math.min(40, height * 0.04);

    const free = floor - copyBottom - gap;
    const wide = flowing.matches
      ? Math.min(width * 0.94, free * SCREEN_RATIO)
      : Math.min(width * 0.82, (floor - navigation - gap) * SCREEN_RATIO);
    const small = clamp(free * SCREEN_RATIO, wide * 0.4, wide * 0.86);
    // Boş alan ekrandan küçükse ekran aşağıdaki açıklamaya değil yukarı taşar.
    const restY = floor - Math.max(free, small / SCREEN_RATIO) / 2;
    size = {
      width,
      wide,
      scale: small / wide,
      restY,
      focusY: flowing.matches ? restY : navigation + (floor - navigation) / 2,
    };
    stage.style.setProperty('--slide-width', `${wide}px`);
    readScroll();
  }

  function readScroll() {
    const travel = innerHeight * (flowing.matches ? FLOW_FOCUS_SCROLL : FOCUS_SCROLL);
    focus = calm.matches ? 0 : smooth(clamp(-hero.getBoundingClientRect().top / travel, 0, 1));
    wake();
  }

  const offsetOf = (index) => {
    const raw = (((index - position) % count) + count) % count;
    return raw > count / 2 ? raw - count : raw;
  };

  function draw() {
    const { width, wide, scale, restY, focusY } = size;
    const halfHeight = wide / SCREEN_RATIO / 2;
    const y = mix(restY, focusY, focus) - halfHeight;
    const turn = calm.matches ? 0 : 1 - focus;

    slides.forEach((slide, index) => {
      const offset = offsetOf(index);
      const near = clamp(offset, -1, 1);
      const distance = Math.abs(offset);
      const fanX = (near * 0.66 + (offset - near) * 0.36) * wide * scale;
      // Odakta komşular kenarlara çekilir, uçları görünür kalır.
      const edgeX = offset * (wide + (width - wide) * 0.28);
      const x = (width - wide) / 2 + mix(fanX, edgeX, focus);
      const depth = -Math.min(distance, 3) * 190 * turn;
      const grow = mix(scale, 1 - Math.min(distance, 1) * 0.06, focus);

      slide.style.transform = `translate3d(${x}px, ${y}px, ${depth}px) rotateX(${turn * 5}deg) rotateY(${-near * 34 * turn}deg) scale(${grow})`;
      slide.style.opacity = clamp(3.1 - distance, 0, 1);
      slide.style.zIndex = 100 - Math.round(distance * 10);
      slide.style.setProperty('--dim', (Math.min(distance, 2) * 0.2).toFixed(3));
    });

    const leaving = flowing.matches ? 0 : focus;
    copy.style.opacity = clamp(1 - leaving * 2.4, 0, 1);
    copy.style.transform = `translate3d(0, ${-leaving * 90}px, 0)`;
    copy.style.visibility = leaving > 0.45 ? 'hidden' : '';
  }

  function label() {
    const current = ((Math.round(target) % count) + count) % count;
    captions.forEach((caption, index) => {
      caption.classList.toggle('current', index === current);
      caption.toggleAttribute('hidden', false);
      caption.setAttribute('aria-hidden', index !== current);
    });
    slides.forEach((slide, index) => slide.setAttribute('aria-hidden', index !== current));
  }

  const moving = () => !paused && !hovered && !drag && focus < 0.08;

  function tick(now) {
    frame = 0;
    const elapsed = Math.min((now - lastFrame) / 1000, 0.05);
    lastFrame = now;

    if (!moving()) nextStep = now + AUTO_STEP_MS;
    else if (now >= nextStep) {
      target = Math.round(target) + 1;
      nextStep = now + AUTO_STEP_MS;
      label();
    }

    const gap = target - position;
    position = calm.matches || Math.abs(gap) < REST ? target : position + gap * (1 - Math.exp(-elapsed * FOLLOW_SPEED));
    draw();

    if (position !== target || drag) wake();
  }

  function wake() {
    if (frame || !visible) return;
    if (performance.now() - lastFrame > 100) lastFrame = performance.now() - 16;
    frame = requestAnimationFrame(tick);
  }

  function step(amount) {
    live.setAttribute('aria-live', 'polite');
    target = Math.round(target) + amount;
    nextStep = performance.now() + AUTO_STEP_MS;
    label();
    wake();
  }

  function setPaused(value) {
    paused = value;
    deck.classList.toggle('paused', paused);
    toggle.classList.toggle('paused', paused);
    toggle.setAttribute('aria-label', paused ? toggle.dataset.play : toggle.dataset.pause);
    if (!paused) live.setAttribute('aria-live', 'off');
  }

  deck.addEventListener('click', ({ target: element }) => {
    const action = element.closest('button')?.dataset.action;
    if (action === 'toggle') setPaused(!paused);
    else if (action) step(action === 'next' ? 1 : -1);
  });

  carousel.addEventListener('keydown', (event) => {
    const amount = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!amount) return;
    event.preventDefault();
    step(amount);
  });

  // Tarayıcının kendi sürükle-bırakı, kaydırma hareketini yarıda keser.
  carousel.addEventListener('dragstart', (event) => event.preventDefault());
  carousel.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return;
    drag = { id: event.pointerId, x: event.clientX, from: target, moved: false };
  });
  carousel.addEventListener('pointermove', (event) => {
    if (drag?.id !== event.pointerId) return;
    const distance = event.clientX - drag.x;
    if (!drag.moved && Math.abs(distance) < DRAG_START_PX) return;
    if (!drag.moved) {
      drag.moved = true;
      carousel.setPointerCapture(event.pointerId);
      carousel.classList.add('dragging');
    }

    const travel = size.wide * mix(size.scale * 0.66, 1, focus);
    target = drag.from - distance / travel;
    position = target;
    wake();
  });
  const release = (event) => {
    if (drag?.id !== event.pointerId) return;
    const { moved, from, x } = drag;
    drag = null;
    carousel.classList.remove('dragging');

    if (moved) {
      const distance = event.clientX - x;
      const nearest = Math.round(target);
      // Ekranın yarısını geçmeyen belirgin bir sürükleme de bir ekran ilerletir.
      target = nearest === from && Math.abs(distance) > DRAG_ADVANCE_PX ? from - Math.sign(distance) : nearest;
      step(0);
    } else if (event.type === 'pointerup') {
      const slide = document.elementFromPoint(event.clientX, event.clientY)?.closest('.slide');
      if (slide) step(Math.round(offsetOf(Number(slide.dataset.index))));
    }
  };
  carousel.addEventListener('pointerup', release);
  carousel.addEventListener('pointercancel', release);

  for (const area of [carousel, deck]) {
    area.addEventListener('pointerenter', (event) => { hovered = event.pointerType === 'mouse'; });
    area.addEventListener('pointerleave', () => { hovered = false; });
    area.addEventListener('focusin', (event) => { hovered = event.target.matches(':focus-visible'); });
    area.addEventListener('focusout', () => { hovered = false; });
  }

  new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    wake();
  }).observe(stage);
  setInterval(() => { if (visible && moving() && !document.hidden) wake(); }, 250);

  const applyCalm = () => {
    if (calm.matches) hero.style.setProperty('--travel', '100svh');
    else hero.style.removeProperty('--travel');
    if (calm.matches) setPaused(true);
    measure();
  };
  calm.addEventListener('change', applyCalm);
  addEventListener('scroll', readScroll, { passive: true });
  new ResizeObserver(measure).observe(stage);
  document.fonts.ready.then(measure);

  setPaused(paused);
  label();
  applyCalm();
}

function setUpCompare() {
  const box = document.querySelector('.compare');
  const range = box.querySelector('input');
  const update = () => box.style.setProperty('--split', `${range.value}%`);
  range.addEventListener('input', update);
  update();
}

function setUpTabs(list) {
  const tabs = [...list.querySelectorAll('[role=tab]')];
  const select = (tab, focus = false) => {
    tabs.forEach((item) => {
      const active = item === tab;
      item.setAttribute('aria-selected', active);
      item.tabIndex = active ? 0 : -1;
      document.getElementById(item.getAttribute('aria-controls')).toggleAttribute('data-idle', !active);
    });
    if (focus) tab.focus();
  };
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => select(tab));
    tab.addEventListener('keydown', ({ key }) => {
      const amount = { ArrowRight: 1, ArrowLeft: -1 }[key];
      if (amount) select(tabs[(index + amount + tabs.length) % tabs.length], true);
    });
  });
}

setUpNavigation();
setUpHero();
setUpCompare();
document.querySelectorAll('[role=tablist]').forEach(setUpTabs);
