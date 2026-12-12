// Shared by every page of the site (12-08): English / 中文 (12-11: Simplified only; Traditional
// was dropped). First visit: the browser's language decides (any zh: 中文, else English).
// The header shows ONE big button with the other language ("中文" / "English"), so someone
// who reads Chinese sees it at once. A pick is remembered on this browser.
// A page calls DM.start(T, render): T = { en: {...}, zhs: {...}, zht: {...} }.
(function () {
  const LANGS = [
    { id: 'en', short: 'EN', name: 'English', html: 'en' },
    { id: 'zhs', short: '简', name: '简体中文', html: 'zh-Hans' },
  ];
  const KEY = 'deskmemory-lang';

  function guess() {
    try { const s = localStorage.getItem(KEY); if (s === 'zht') return 'zhs'; if (LANGS.some(l => l.id === s)) return s; } catch (e) { /* blocked */ }
    const list = (navigator.languages && navigator.languages.length) ? navigator.languages : [navigator.language || 'en'];
    const first = String(list[0] || 'en').toLowerCase();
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
      if (box) {                      // the button offers the OTHER language
        const other = LANGS.find(l => l.id !== lang);
        box.innerHTML = `<button type="button" data-l="${other.id}" lang="${other.html}" title="${other.name}"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.6 2.6 3.8 5.6 3.8 9s-1.2 6.4-3.8 9c-2.6-2.6-3.8-5.6-3.8-9S9.4 5.6 12 3Z"/></svg>${other.id === 'en' ? 'English' : '中文'}</button>`;
      }
      render && render(t, lang);
    }
    if (box) {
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
