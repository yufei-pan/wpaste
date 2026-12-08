// Light or dark before the first paint: the choice the theme switch stored,
// else the device's own scheme. Loaded as a blocking script in <head>, before
// the stylesheet, by the board page (index.html; scripts.js keeps it current
// there) and by preview's frame page (plugins/preview/templates/frame.html), so
// both follow one rule. A file, not an inline script: the frame page's CSP
// refuses inline script.
(function () {
    var theme = null;
    try { theme = localStorage.getItem('wpaste-theme'); } catch (e) {}
    if (theme !== 'light' && theme !== 'dark') {
        theme = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    }
    document.documentElement.dataset.theme = theme;
})();
