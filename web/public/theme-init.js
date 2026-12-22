// Applies the saved theme before the first paint, so there is no flash or layout shift.
// An external file (not an inline script) so the Content-Security-Policy can forbid inline scripts.
(function () {
  try {
    var theme = localStorage.getItem('nightshift.theme');
    if (theme === 'dark' || theme === 'light')
      document.documentElement.setAttribute('data-theme', theme);
  } catch (e) {
    /* storage unavailable: follow the system theme */
  }
})();
