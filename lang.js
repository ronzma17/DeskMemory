// One button for the other language. Keep direct links to the older zh-Hant pages working.
(function () {
  const LANGS = [
    { id: 'en', name: 'English', html: 'en', path: '/', label: 'Language' },
    { id: 'zhs', name: '中文', html: 'zh-Hans', path: '/zh/', label: '语言' },
    { id: 'zht', html: 'zh-Hant', path: '/zh-hant/', label: '語言' },
  ];
  const KEY = 'deskmemory-lang';
  const byId = id => LANGS.find(l => l.id === id);
  const fixed = byId(document.querySelector('meta[name="dm-lang"]')?.content);
  const requested = byId(new URLSearchParams(location.search).get('lang'));
  function guess() {
    try {
      const saved = byId(localStorage.getItem(KEY));
      if (saved) return saved.id === 'zht' ? byId('zhs') : saved;
    } catch (_) { /* storage may be blocked */ }
    const first = navigator.languages?.[0] || navigator.language || 'en';
    return byId(/^zh(?:-|$)/i.test(first) ? 'zhs' : 'en');
  }
  function save(lang) {
    try { localStorage.setItem(KEY, lang.id); return true; } catch (_) { return false; }
  }

  const esc = (s) => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function start(T, render) {
    // Direct visits to the Chinese editions take precedence over prior choices.
    let lang = requested || (fixed && fixed.id !== 'en' ? fixed : guess());
    const box = document.getElementById('langs');
    const picker = document.createElement('button');
    if (box) {
      picker.type = 'button';
      box.replaceChildren(picker);
      picker.addEventListener('click', () => {
        lang = byId(picker.dataset.l);
        apply(true);
      });
    }
    function apply(userChange) {
      const saved = save(lang);
      const url = new URL(location.href);
      if (userChange || requested) {
        if (fixed && saved) url.searchParams.delete('lang');
        else url.searchParams.set('lang', lang.id);
      }
      if (fixed && fixed !== lang) {
        url.pathname = lang.path;
        if (userChange) location.assign(url);
        else location.replace(url);
        return;
      }
      if (userChange && url.href !== location.href) history.replaceState(null, '', url);
      const t = T[lang.id] || T.en;
      document.documentElement.lang = lang.html;
      document.documentElement.dataset.lang = lang.id;
      const other = byId(lang.id === 'en' ? 'zhs' : 'en');
      picker.dataset.l = other.id;
      picker.lang = other.html;
      picker.textContent = other.name;
      box?.setAttribute('aria-label', lang.label);
      document.querySelectorAll('[data-t]').forEach(el => {
        const v = t[el.dataset.t]; if (typeof v === 'string') el.textContent = v;
      });
      document.querySelectorAll('[data-alt]').forEach(el => { const v = t[el.dataset.alt]; if (v) el.alt = v; });
      if (t.title) document.title = t.title;
      render && render(t, lang.id);
      document.querySelectorAll('a[href]').forEach(a => {
        if (a.origin !== location.origin) return;
        if (/^\/(?:terms|privacy|thanks|changelog)\.html$/.test(a.pathname)) a.search = '?lang=' + lang.id;
        if (!fixed && /^\/(?:zh(?:-hant)?\/)?$/.test(a.pathname)) {
          a.pathname = lang.path;
          if (!saved) a.search = '?lang=' + lang.id;
        }
      });
    }
    apply(false);
    // The navigation wraps on phones. Keep anchor links below its actual height.
    const header = document.querySelector('header');
    if (header) {
      const measure = () => document.documentElement.style.setProperty('--header-height', header.offsetHeight + 'px');
      measure();
      if (window.ResizeObserver) new ResizeObserver(measure).observe(header);
    }
  }
  window.DM = { start, esc, home: id => byId(id).path };
})();
