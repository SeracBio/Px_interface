"""
The cookie login of the Px sites (user requests 2026-12-09: a fixed sign-in form that 1Password fills, in place of the
browser's Basic Auth box; production too). nginx sends /login, /logout (production) and /dev/login, /dev/logout (the
dev site) here (127.0.0.1:PORT). It checks the session cookie of each site itself on /Px_interface/ and
/dev/Px_interface/: a map from the cookie to the session key that provision-webapp.sh writes at boot.
-GET <site>/login: the sign-in form, as the 1Password developer guide asks: one <form method="post">, an id, a name, a
 <label> and an autocomplete value on each field, a submit button, and no field that a script adds or removes.
 nginx serves the photo and the logo of the form from /login/ (S3 login/).
-POST <site>/login: nginx checks the username and password against the Basic Auth file of the site (CHECK). If nginx
 accepts them, set the cookie of the site and go to `next` (a page of that site, with its #fragment); else show the
 form again.
-GET <site>/logout: clear the cookie of the site, then show the form.
Python standard library only (the system python3 of Amazon Linux 2023).
"""
import base64
import html
import http.server
import os
import string
import urllib.error
import urllib.parse
import urllib.request

PORT = 8081                              # nginx proxies /login, /logout, /dev/login and /dev/logout here
CHECK = 'http://127.0.0.1:8082/check'    # nginx auth_basic with the site's .htpasswd: 200 when it accepts the login
TOKEN_FILE = '/etc/px-login/token'       # the session key (provision-webapp.sh, new at each boot)
HOURS = float(os.environ.get('PX_LOGIN_HOURS', 12))   # the life of a sign-in (Terraform login_hours)
SITES = {                                # URL prefix: (page title, the pages behind the login, the cookie nginx maps)
    '': ('Serac Px interface', '/Px_interface/', 'px'),
    '/dev': ('Serac Px interface (dev)', '/dev/Px_interface/', 'px_dev'),
}

PAGE = string.Template('''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:,">
<title>$title: sign in</title>
<style>
body {font-family: system-ui, sans-serif; margin: 0}
#band {display: flex; justify-content: center; margin-top: 20vh; background: #a9cde8 url(/login/cover.jpg) center / cover}
main {background: #fff; padding: 24px 12px}
form {position: relative; box-sizing: border-box; width: min(334px, 100vw - 24px); padding: 6px 14px 14px; border: 3px solid #000; border-radius: 8px}
#logo {position: absolute; top: 4px; right: 14px; width: 46px}
h1 {font-size: 18px; margin: 0 54px 8px 0}
label {display: block; font-size: 13px; margin: 14px 0 4px}
input {width: 100%; box-sizing: border-box; padding: 8px; font-size: 14px}
button {margin-top: 20px; width: 100%; padding: 9px; font-size: 14px; cursor: pointer}
#error {color: #b00020; font-size: 13px; margin: 12px 0 0}
#error:empty {display: none}
</style>
</head>
<body>
<div id="band"><main>
<form id="login" method="post" action="$action">
<img id="logo" src="/login/logo.jpg" alt="Serac">
<h1>$title</h1>
<input type="hidden" id="next" name="next" value="$next">
<label for="username">Username</label>
<input type="text" id="username" name="username" autocomplete="username" autocapitalize="none" spellcheck="false" required autofocus>
<label for="password">Password</label>
<input type="password" id="password" name="password" autocomplete="current-password" required>
<button type="submit" id="sign-in">Sign in</button>
<p id="error" role="alert">$error</p>
</form>
</main></div>
<script>document.getElementById("next").value += location.hash;</script>
</body>
</html>
''')


def password_ok(user, password):
    """True when nginx accepts the username and password (the Basic Auth file of the site, at CHECK)."""
    auth = base64.b64encode(f'{user}:{password}'.encode()).decode()
    try:
        return urllib.request.urlopen(urllib.request.Request(CHECK, headers={'Authorization': f'Basic {auth}'}),
                                      timeout=5).status == 200
    except urllib.error.HTTPError:
        return False


def safe_next(prefix, url):
    """The page to open after the sign-in on the site at `prefix`: `url` when it is a page of that site (no other
    site, no line break for a header), else the home page of the site."""
    home = SITES[prefix][1]
    return url if url.startswith(home) and not set(url) & set('\r\n') else home


def cookie(prefix, value, seconds):
    """The session cookie of the site at `prefix`: `value` for `seconds`, sent only to that site over HTTPS, hidden
    from scripts."""
    return f'{SITES[prefix][2]}={value}; Path={prefix}/; Max-Age={int(seconds)}; Secure; HttpOnly; SameSite=Lax'


class Login(http.server.BaseHTTPRequestHandler):
    def send(self, code, headers=(), body=''):
        """Send the status, the headers and an HTML body."""
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def form(self, prefix, nxt, error='', code=200):
        self.send(code, body=PAGE.substitute(title=SITES[prefix][0], action=f'{prefix}/login',
                                             next=html.escape(nxt), error=html.escape(error)))

    def do_GET(self):
        path, _, query = self.path.partition('?')
        prefix, _, action = path.rpartition('/')
        if action == 'logout':
            self.send(303, [('Location', f'{prefix}/login'), ('Set-Cookie', cookie(prefix, '', 0))])
        else:
            self.form(prefix, safe_next(prefix, query.partition('next=')[2]))

    def do_POST(self):
        prefix = self.path.partition('?')[0].rpartition('/')[0]
        f = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get('Content-Length', 0))).decode())
        get = lambda k: f.get(k, [''])[0]
        nxt = safe_next(prefix, get('next'))
        if password_ok(get('username'), get('password')):
            self.send(303, [('Location', nxt), ('Set-Cookie', cookie(prefix, self.server.token, HOURS * 3600))])
        else:
            self.form(prefix, nxt, 'Wrong username or password.', 401)


def serve(port=PORT, token_file=TOKEN_FILE):
    """The login server on 127.0.0.1:`port` (0: a free port) with the session key in `token_file`."""
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', port), Login)
    with open(token_file) as f:
        srv.token = f.read().strip()
    return srv


if __name__ == '__main__':
    serve().serve_forever()
