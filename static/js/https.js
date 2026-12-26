// The session cookie is Secure, so over plain HTTP the browser drops it and a board login never sticks. Hop to HTTPS on
// the default port (left alone for localhost and explicit-port dev URLs). Loaded only with PREFER_SECURE_COOKIES, first
// in the head (templates/index.html); a file, as the page's policy lets no script run that is written into the page.
if (location.protocol === 'http:' && !location.port &&
    !/^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname)) {
    location.replace('https://' + location.host + location.pathname + location.search + location.hash);
}
