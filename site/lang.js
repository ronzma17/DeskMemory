// Shared by every page of the site (12-08): English / 简体 / 繁體.
// First visit: the browser's language decides (zh-TW / HK / MO / Hant: Traditional; other zh:
// Simplified; anything else: English). A pick in the header is remembered on this browser.
// A page calls DM.start(T, render): T = { en: {...}, zhs: {...}, zht: {...} }.
(function () {
  const LANGS = [
    { id: 'en', short: 'EN', name: 'English', html: 'en' },
    { id: 'zhs', short: '简', name: '简体中文', html: 'zh-Hans' },
    { id: 'zht', short: '繁', name: '繁體中文', html: 'zh-Hant' },
  ];
  const KEY = 'deskmemory-lang';

  function guess() {
    try { const s = localStorage.getItem(KEY); if (LANGS.some(l => l.id === s)) return s; } catch (e) { /* blocked */ }
    const list = (navigator.languages && navigator.languages.length) ? navigator.languages : [navigator.language || 'en'];
    const first = String(list[0] || 'en').toLowerCase();
    if (/^zh-(tw|hk|mo|hant)/.test(first)) return 'zht';
    if (first.indexOf('zh') === 0) return 'zhs';
    return 'en';
  }

  const esc = (s) => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function start(T, render) {
    let lang = guess();
    const box = document.getElementById('langs');
    function apply() {
      const t = T[lang] || T.en;
      document.documentElement.lang = LANGS.find(l => l.id === lang).html;
      document.documentElement.dataset.lang = lang;
      document.querySelectorAll('[data-t]').forEach(el => {
        const v = t[el.dataset.t]; if (typeof v === 'string') el.textContent = v;
      });
      document.querySelectorAll('[data-alt]').forEach(el => { const v = t[el.dataset.alt]; if (v) el.alt = v; });
      if (t.title) document.title = t.title;
      if (box) box.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.l === lang)));
      render && render(t, lang);
    }
    if (box) {
      box.innerHTML = LANGS.map(l => `<button type="button" data-l="${l.id}" title="${l.name}" aria-label="${l.name}">${l.short}</button>`).join('');
      box.addEventListener('click', (e) => {
        const b = e.target.closest('button'); if (!b) return;
        lang = b.dataset.l;
        try { localStorage.setItem(KEY, lang); } catch (err) { /* fine */ }
        apply();
      });
    }
    apply();
  }
  window.DM = { start, esc };
})();
