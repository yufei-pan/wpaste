// Light or dark: the one theme rule. wpasteTheme() gives the choice the theme
// switch stored, else the device's own scheme. Loaded as a blocking script in
// <head>, before the stylesheet, by the board page (index.html), it applies the
// rule before the first paint; scripts.js calls the same function to keep it
// current. A file, not an inline script, so a plugin's page under the default
// plugin CSP (which refuses inline script) can load it too.
window.wpasteTheme = function () {
    var stored = null;
    try { stored = localStorage.getItem('wpaste-theme'); } catch (e) { /* storage blocked */ }
    if (stored === 'light' || stored === 'dark') return stored;
    return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
};
document.documentElement.dataset.theme = wpasteTheme();
