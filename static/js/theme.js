// Light or dark: the one theme rule, and what keeps a page on it. wpasteTheme()
// gives the choice the theme switch stored, else the device's own scheme.
// Loaded as a blocking script in <head>, before the stylesheet, by the board
// page (index.html) and by a plugin's page of its own (the EPUB reader), it
// applies the rule before the first paint (data-theme on <html>), and again
// whenever the answer may have changed: the device's scheme changes, another
// tab stores or clears a choice (the storage event), or the page comes back
// from the back/forward cache (pageshow: such a page runs no script again, and
// may have missed a storage event). Each time that changes what shows, it fires
// `wpaste-theme` on window, so whatever draws in the theme's colours can follow
// (the board's switch; a book's pages). A file, not an inline script, so a
// plugin's page under the default plugin CSP (which refuses inline script) can
// load it too.
window.wpasteTheme = function () {
    var stored = null;
    try { stored = localStorage.getItem('wpaste-theme'); } catch (e) { /* storage blocked */ }
    if (stored === 'light' || stored === 'dark') return stored;
    return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
};
(function () {
    // Only a change fires the event: the storage event comes for every key any
    // other tab writes (a reader keeps its place there on every page turn).
    function applyTheme() {
        var theme = wpasteTheme();
        if (document.documentElement.dataset.theme === theme) return;
        document.documentElement.dataset.theme = theme;
        window.dispatchEvent(new Event('wpaste-theme'));
    }
    applyTheme();
    matchMedia('(prefers-color-scheme: dark)').addEventListener('change', applyTheme);
    window.addEventListener('storage', applyTheme);
    window.addEventListener('pageshow', applyTheme);
})();
