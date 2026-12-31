// A plain script that runs before the first paint, so that a dark window never flashes white.
function applyTheme() {
  const chosen = /(?:^|; )cad-theme=(\w+)/.exec(document.cookie)?.[1];
  const dark = chosen === 'dark' || (chosen === 'app' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
}
applyTheme();
// A file of the page did not load, so nothing here would ever work: try once more, then say so.
addEventListener('error', ({ target }) => {
  if (target?.tagName !== 'SCRIPT' && target?.tagName !== 'LINK') return;
  if (performance.getEntriesByType('navigation')[0]?.type !== 'reload') return setTimeout(() => location.reload(), 1000);
  document.getElementById('sLost').firstElementChild.textContent = 'The window did not load. Reload it, or ask Claude to open it again.';
  document.getElementById('sLost').hidden = false;
}, true);
