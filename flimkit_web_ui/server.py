import base64
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from flimkit.plugins import plugin_config
try:
    from flimkit.plugins import get_setting, register_setting
except ImportError:
    # FLIMKit 0.15.1 and older: config.json and the environment only
    get_setting = None
    register_setting = None

from . import api, bridge

_HERE = os.path.dirname(os.path.abspath(__file__))
_STATIC = {
    '/': ('page.html', 'text/html; charset=utf-8'),
    '/core.js': ('core.js', 'application/javascript; charset=utf-8'),
    '/fov.js': ('fov.js', 'application/javascript; charset=utf-8'),
    '/modes.js': ('modes.js', 'application/javascript; charset=utf-8'),
}
_server = None
_lock = threading.Lock()


DEFAULT_PORT = 8766


HOST_SETTING = 'web_ui.host'
PORT_SETTING = 'web_ui.port'
HOSTS = [('127.0.0.1', 'This computer only'),
         ('0.0.0.0', 'Other computers too (needs FLIMKIT_WEB_PASSWORD)')]


def register_settings():
    # File > Preferences > Plugins; an address or port already in config.json is the default
    if register_setting is None:
        return
    cfg = plugin_config('web_ui')
    host = str(cfg.get('host', '127.0.0.1') or '127.0.0.1')
    choices = list(HOSTS)
    if host not in [v for v, _ in choices]:
        choices.append((host, host + ' (from config.json)'))
    register_setting(HOST_SETTING, 'Web UI accepts connections from', choices, default=host)
    try:
        port = int(cfg.get('port') or DEFAULT_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    if port < 1 or port > 65535:
        port = DEFAULT_PORT
    register_setting(PORT_SETTING, 'Web UI port', kind='int', default=port,
                     minimum=1, maximum=65535)


def _setting(setting_id):
    if get_setting is None:
        return None
    try:
        return get_setting(setting_id)
    except Exception:
        return None


def _chosen_port():
    # a chosen port is used as given; the default one moves if it is taken
    env = os.environ.get('FLIMKIT_WEB_PORT')
    if env:
        return env
    value = _setting(PORT_SETTING)
    if value is not None:
        return value if value != DEFAULT_PORT else None
    return plugin_config('web_ui').get('port')


def _address():
    host = (os.environ.get('FLIMKIT_WEB_HOST') or _setting(HOST_SETTING)
            or plugin_config('web_ui').get('host', '127.0.0.1'))
    return host, int(_chosen_port() or DEFAULT_PORT)


def exposure_note(host):
    if host in _LOCAL_HOSTS or os.environ.get('FLIMKIT_WEB_PASSWORD', '') != '':
        return ''
    return ('[web_ui] listening on ' + host + ' without FLIMKIT_WEB_PASSWORD: requests '
            'from other computers are refused until a password is set')


def url():
    host, port = _address()
    if _server is not None:
        port = _server.server_address[1]
    if host in ('', '0.0.0.0', '::'):
        host = '127.0.0.1'
    return 'http://' + host + ':' + str(port)


def authorised(header):
    password = os.environ.get('FLIMKIT_WEB_PASSWORD', '')
    if password == '':
        return True
    if not header or header.startswith('Basic ') == False:
        return False
    try:
        given = base64.b64decode(header[6:], validate=True)
    except Exception:
        return False
    expected = (os.environ.get('FLIMKIT_WEB_USER', 'flimkit') + ':' + password).encode('utf-8')
    return hmac.compare_digest(given, expected)


_LOCAL_HOSTS = ('127.0.0.1', 'localhost', '::1')


def host_allowed(header):
    if os.environ.get('FLIMKIT_WEB_PASSWORD', '') != '':
        return True
    if not header:
        return True
    header = header.strip().lower()
    if header.startswith('['):
        name = header[1:header.find(']')]
    else:
        name = header.split(':')[0]
    return name in _LOCAL_HOSTS


def make_handler(app):

    class Handler(BaseHTTPRequestHandler):

        def log_message(self, fmt, *args):
            pass

        def _send(self, status, body, ctype, extra=None):
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, payload, status=200):
            self._send(status, json.dumps(payload, default=str).encode('utf-8'), 'application/json')

        def _allowed(self):
            if host_allowed(self.headers.get('Host')) == False:
                self._send(403, b'Without a password FLIMKit only answers to localhost. Set FLIMKIT_WEB_PASSWORD to reach it from another address.', 'text/plain')
                return False
            if authorised(self.headers.get('Authorization')) == True:
                return True
            self._send(401, b'authentication required', 'text/plain',
                       {'WWW-Authenticate': 'Basic realm="FLIMKit", charset="UTF-8"'})
            return False

        def do_GET(self):
            parsed = urlparse(self.path)
            q = parse_qs(parsed.query)
            path = parsed.path
            if path == '/healthz':
                self._send(200, b'ok', 'text/plain')
                return
            if self._allowed() == False:
                return
            try:
                if path in _STATIC:
                    nam, ctype = _STATIC[path]
                    with open(_HERE + os.sep + nam, 'rb') as f:
                        self._send(200, f.read(), ctype)
                elif path == '/api/state':
                    self._json(api.get_state(app))
                elif path == '/api/fig.png':
                    png, geom, rev = bridge.render(app, q.get('key', ['fov'])[0])
                    self._send(200, png, 'image/png', {'X-Geom': json.dumps(geom), 'X-Rev': str(rev)})
                elif path == '/api/fit.png':
                    ids = [int(x) for x in q.get('ids', [''])[0].split(',') if x != '']
                    result = api.fit_result(app, q.get('src', ['roi'])[0], ids)
                    self._send(200, api.fit_png(result), 'image/png')
                elif path == '/api/browse':
                    self._json(api.list_dir(q.get('dir', ['~'])[0]))
                elif path == '/api/result_image':
                    self._send(200, api.result_image(app, int(q.get('i', ['0'])[0])), 'image/png')
                else:
                    self._send(404, b'not found', 'text/plain')
            except TimeoutError as exc:
                self._json({'ok': False, 'busy': True, 'error': str(exc), 'notes': bridge.drain_notes()}, status=503)
            except ValueError as exc:
                self._json({'ok': False, 'error': str(exc)}, status=404)
            except Exception as exc:
                self._json({'ok': False, 'error': str(exc)}, status=500)

        def do_POST(self):
            length = int(self.headers.get('Content-Length', 0) or 0)
            raw = self.rfile.read(length)
            if self._allowed() == False:
                return
            if self.headers.get('X-FLIMKit') != '1':
                self._send(403, b'missing X-FLIMKit header', 'text/plain')
                return
            try:
                payload = json.loads(raw or b'{}')
                if self.path == '/api/set':
                    self._json({'ok': True, 'notes': api.set_fields(app, payload)})
                elif self.path == '/api/action':
                    out = api.run_action(app, payload.get('name', ''), payload.get('args') or {})
                    out['ok'] = True
                    self._json(out)
                else:
                    self._send(404, b'not found', 'text/plain')
            except Exception as exc:
                self._json({'ok': False, 'error': str(exc), 'notes': bridge.drain_notes()}, status=400)

    return Handler


class _Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != 'nt'


def bind(handler):
    host, port = _address()
    try:
        return _Server((host, port), handler)
    except OSError as exc:
        if _chosen_port():
            raise
        server = _Server((host, 0), handler)
        print(f'[web_ui] port {port} is taken ({exc.strerror}), using {server.server_address[1]}')
        return server


def start(app):
    global _server
    with _lock:
        if _server is not None:
            return _server
        bridge.install_dialogs()
        bridge.install_roi_hooks()
        bridge.hook_progress()
        server = bind(make_handler(app))
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        _server = server
        print('[web_ui] serving ' + url())
        note = exposure_note(server.server_address[0])
        if note != '':
            print(note)
        return server
