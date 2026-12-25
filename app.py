import dash
from dash import Dash, Input, Output, clientside_callback, page_container
import dash_mantine_components as dmc
from asset_url import stamp_asset_urls
from navbar import create_navbar
from ui.tokens import MANTINE_THEME as _TOKENS_MANTINE_THEME

# Configure React 18 for DMC 2.8.0
dash._dash_renderer._set_react_version('18.2.0')

MANTINE_THEME = {
    **_TOKENS_MANTINE_THEME,
    "primaryColor": "bravesBlue",
}

app = Dash(
    __name__,
    assets_ignore=r'gridstack.*|jspdf\.umd\.min\.js',
    external_stylesheets=[],
    external_scripts=[],
    title='Splashboard TFB',
    update_title=None,
    use_pages=True,
    suppress_callback_exceptions=True,
    backend="fastapi"
)
server = app.server
stamp_asset_urls(app.css._resources)
stamp_asset_urls(app.scripts._resources)

# One pass after the parser has waited on the head stylesheets. A failed
# same-origin sheet has no CSSStyleSheet; clone it once and drop the failed node.
_STYLESHEET_RETRY = """<script>
(function () {
  var links = document.querySelectorAll('head link[rel="stylesheet"]');
  for (var i = 0; i < links.length; i++) {
    var link = links[i];
    if (link.getAttribute('data-retry')) {
      continue;
    }
    var loaded = false;
    try {
      loaded = !!link.sheet;
    } catch (err) {
      loaded = false;
    }
    if (loaded) {
      continue;
    }
    var next = link.cloneNode(false);
    next.setAttribute('data-retry', '1');
    if (!link.parentNode) {
      continue;
    }
    link.parentNode.insertBefore(next, link.nextSibling);
    link.parentNode.removeChild(link);
  }
})();
</script>"""

app.index_string = """<!DOCTYPE html>
<html>
    <head>
        {%metas%}
        <title>{%title%}</title>
        {%favicon%}
        {%css%}
        """ + _STYLESHEET_RETRY + """
    </head>
    <body>
        <!--[if IE]><script>
        alert("Dash v2.7+ does not support Internet Explorer. Please use a newer browser.");
        </script><![endif]-->
        {%app_entry%}
        <footer>
            {%config%}
            {%scripts%}
            {%renderer%}
        </footer>
    </body>
</html>"""

def serve_layout():
    from auth.current import get as current_principal

    return dmc.MantineProvider(
        theme=MANTINE_THEME,
        forceColorScheme="light",
        children=dmc.AppShell(
            [
                dmc.AppShellHeader(
                    create_navbar(current_principal()),
                    className="app-navbar no-print",
                    px=0,
                ),
                dmc.AppShellMain(page_container, className="app-main-content"),
            ],
            header={"height": 60},
            padding=0,
            className="app-shell",
            id="app-shell",
        ),
    )


app.layout = serve_layout

clientside_callback(
    """
    function(pathname) {
        var api = window.dash_clientside && window.dash_clientside.page_nav;
        if (api && api.sync) {
            api.sync(pathname);
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output('app-page-nav-sync', 'data'),
    Input('_pages_location', 'pathname'),
)

# FastAPI runs this hook only for `/` and `/_dash-*`. A cold first GET of
# `/team-stats` or `/game/...` would otherwise render index() before assets
# are walked, so the HTML omits assets/report.css and assets/*.js. Setup
# clears the global callback list tests read. Copy it back. The flag stays
# set, so a later request does not register those callbacks twice.
import dash._callback as _dash_callback
from dash.fingerprint import check_fingerprint as _dash_check_fingerprint
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from auth.config import load_config, prepare_storage
from auth.cookie import COOKIE_NAME
from auth.gate import AuthGate
from auth.policy import SESSION_MAX_AGE
from auth.routes import mount as mount_auth
from poll_log import PollObservabilityMiddleware


def _should_emit_hsts(cfg):
    return bool(getattr(cfg, 'fly', False) and getattr(cfg, 'https_only', False))


def _is_immutable_static(method, path, query):
    if method not in ('GET', 'HEAD'):
        return False
    if path.startswith('/assets/'):
        return any(part.startswith('m=') and len(part) > 2 for part in query.split('&'))
    if path.startswith('/_dash-component-suites/'):
        try:
            _, has_fp = _dash_check_fingerprint(path)
            return bool(has_fp)
        except Exception:
            return False
    return False


class _SecurityAndAssetHeadersMiddleware:
    """Attach baseline browser security headers and immutable caching for fingerprinted static assets."""

    def __init__(self, asgi_app, emit_hsts=False):
        self.app = asgi_app
        self.emit_hsts = bool(emit_hsts)

    async def __call__(self, scope, receive, send):
        if scope.get('type') != 'http':
            await self.app(scope, receive, send)
            return
        method = str(scope.get('method') or '').upper()
        path = str(scope.get('path') or '')
        query = (scope.get('query_string') or b'').decode('latin-1')
        is_immutable = _is_immutable_static(method, path, query)

        async def _send(message):
            if message.get('type') == 'http.response.start':
                headers = MutableHeaders(scope=message)
                headers.setdefault('x-content-type-options', 'nosniff')
                headers.setdefault('x-frame-options', 'DENY')
                headers.setdefault('referrer-policy', 'same-origin')
                if self.emit_hsts:
                    headers.setdefault('strict-transport-security', 'max-age=31536000')
                if is_immutable and int(message.get('status') or 0) == 200:
                    headers['cache-control'] = 'public, max-age=31536000, immutable'
            await send(message)

        await self.app(scope, receive, _send)


_auth_config = load_config()
prepare_storage()
mount_auth(server)
# add_middleware inserts at the front. Register inner middlewares first so a
# request flows SecurityHeaders -> GZip -> Session -> PollObservability -> Gate -> Dash.
server.add_middleware(AuthGate)
server.add_middleware(PollObservabilityMiddleware)
server.add_middleware(
    SessionMiddleware,
    secret_key=_auth_config.session_secret,
    session_cookie=COOKIE_NAME,
    max_age=SESSION_MAX_AGE,
    same_site='lax',
    https_only=_auth_config.https_only,
    path='/',
)
server.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)
server.add_middleware(
    _SecurityAndAssetHeadersMiddleware,
    emit_hsts=_should_emit_hsts(_auth_config),
)

app._setup_server()
_dash_callback.GLOBAL_CALLBACK_LIST.extend(app._callback_list)


if __name__ == '__main__':
    app.run(debug=True)
