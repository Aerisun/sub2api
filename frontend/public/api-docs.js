// Shared by the standalone documentation pages, independent of the dashboard bundle.
(() => {
  const root = document.documentElement;
  const toggle = document.querySelector('.docs-theme-toggle');
  function applyTheme(theme) {
    const dark = theme === 'dark' || (!theme && window.matchMedia?.('(prefers-color-scheme: dark)').matches);
    root.classList.toggle('dark', Boolean(dark));
    if (!toggle) return;
    const label = dark ? '切换到浅色模式' : '切换到深色模式';
    toggle.title = label;
    toggle.setAttribute('aria-label', label);
    toggle.querySelector('path')?.setAttribute('d', dark
      ? 'M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5'
      : 'M20.9 13.1A9 9 0 0 1 10.9 3.1a9 9 0 1 0 10 10Z');
  }
  try { applyTheme(localStorage.getItem('theme')); } catch { applyTheme(null); }
  toggle?.addEventListener('click', () => {
    const theme = root.classList.contains('dark') ? 'light' : 'dark';
    applyTheme(theme);
    try { localStorage.setItem('theme', theme); } catch { /* Private browser storage may be disabled. */ }
  });
  window.addEventListener('storage', event => {
    if (event.key === 'theme') applyTheme(event.newValue);
  });

  for (const box of document.querySelectorAll('[data-command-box]')) {
    const tabs = [...box.querySelectorAll('[data-command-os]')];
    function activate(selected) {
      for (const tab of tabs) {
        const current = tab === selected;
        tab.setAttribute('aria-selected', String(current));
        tab.tabIndex = current ? 0 : -1;
        const panel = document.getElementById(tab.getAttribute('aria-controls'));
        if (panel) panel.hidden = !current;
      }
    }
    tabs.forEach((tab, index) => {
      tab.addEventListener('click', () => activate(tab));
      tab.addEventListener('keydown', event => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
        event.preventDefault();
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
          : (index + (event.key === 'ArrowLeft' ? -1 : 1) + tabs.length) % tabs.length;
        activate(tabs[next]);
        tabs[next].focus();
      });
    });
  }

  const toast = document.getElementById('copy-toast');
  let hideToast;
  function notify(message) {
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add('docs-visible');
    clearTimeout(hideToast);
    hideToast = setTimeout(() => toast.classList.remove('docs-visible'), 2200);
  }
  document.addEventListener('click', async event => {
    const button = event.target.closest('.docs-copy');
    if (!button) return;
    const code = button.closest('[data-command-box]')?.querySelector('[data-command-panel]:not([hidden]) code')
      ?? document.getElementById(button.dataset.target);
    const value = button.dataset.copy ?? code?.textContent;
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      notify(code?.dataset.requiresKey === 'true' ? '已复制，请替换示例密钥' : '已复制');
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code || button);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      notify('已选中内容，请手动复制');
    }
  });

  const priceSearch = document.getElementById('search');
  priceSearch?.addEventListener('input', () => {
    const query = priceSearch.value.trim().toLowerCase();
    let matches = 0;
    for (const row of document.querySelectorAll('tr[data-search]')) {
      row.hidden = !row.dataset.search.toLowerCase().includes(query);
      if (!row.hidden) matches++;
    }
    document.getElementById('empty').style.display = matches ? 'none' : 'block';
  });
})();
