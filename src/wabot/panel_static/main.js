// Start: every other script of the page is loaded by now (they all run before this one),
// so the account is asked for last and the page is drawn with all its tabs ready.
api('/api/me').then(showApp).catch(() => showLogin());
