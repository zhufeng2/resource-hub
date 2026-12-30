"""Public-client OAuth authorization code + S256 PKCE, DCR and rotating refresh tokens."""
import asyncio
import hmac
import html
import logging
import os
import re
from urllib.parse import urlencode, urlsplit, urlunsplit

from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from backend.store import (
    ALL_OAUTH_SCOPE,
    LoginRateLimited,
    MAX_PASSWORD_LENGTH,
    OAUTH_SCOPES,
    digest,
    normalize_scopes,
)

SCOPE_DESCRIPTIONS = {
    'search': '搜索公开夸克资源并查看本账号配额与历史',
    'drive:read': '读取你在个人主页绑定的夸克网盘目录、文件详情与任务状态',
    'drive:write': '修改你绑定的夸克网盘（创建目录/文本、转存、重命名、移动、归零视频观看进度，包含破坏性操作）',
}

NO_STORE = {'Cache-Control': 'no-store', 'Pragma': 'no-cache'}
log = logging.getLogger('uvicorn.error')


def error(name, status=400, description=None):
    body = {'error': name}
    if description:
        body['error_description'] = description
    return JSONResponse(body, status_code=status, headers=NO_STORE)


def authorization_cookie(ticket):
    # Each login page needs its own binding: a second tab or a refresh must not
    # invalidate another pending authorization in the same browser.
    return 'rh_authorize_' + digest(ticket)[:24]


def callback(uri, params):
    parts = urlsplit(uri)
    extra = urlencode(params)
    if parts.query and extra:
        sep = '' if parts.query.endswith('&') else '&'
        query = f'{parts.query}{sep}{extra}'
    else:
        query = parts.query or extra
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ''))


def login_page(ticket, message='', status=200, scopes='search'):
    message, ticket = html.escape(message), html.escape(ticket, quote=True)
    granted = [s for s in OAUTH_SCOPES if s in set((scopes or 'search').split())] or ['search']
    scope_items = ''.join(
        f'<li><strong>{html.escape(s)}</strong>：{html.escape(SCOPE_DESCRIPTIONS[s])}</li>'
        for s in granted
    )
    response = HTMLResponse(f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>连接 Resource Hub</title>
<link rel="icon" type="image/svg+xml" href="/assets/favicon.svg">
<link rel="stylesheet" href="/assets/style.css"><link rel="stylesheet" href="/assets/glass.css"><body>
<header class="header"><a class="brand" href="/"><span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i></span><span>Resource Hub<span class="brand-caption">资源检索</span></span></a></header>
<main><section class="login-view"><div class="login-card"><span class="eyebrow">CONNECT YOUR WORKSPACE</span><h1>连接 Resource Hub</h1>
<p class="muted">本次连接将向客户端授予以下权限：</p>
<ul class="muted">{scope_items}</ul>
<p class="form-error" role="alert">{message}</p><form method="post" action="/oauth/authorize" data-login-form>
<input type="hidden" name="ticket" value="{ticket}">
<label for="username">用户名或绑定邮箱</label><input id="username" name="username" autocomplete="username" maxlength="254" required>
<label for="password">密码</label><input id="password" type="password" name="password" autocomplete="current-password" maxlength="256" required>
<button class="primary full" name="action" value="allow">登录并同意授权</button>
<button class="text-button full" name="action" value="deny" formnovalidate>取消</button></form>
<p class="login-help">需要账号或忘记密码？请联系管理员</p></div></section></main><script src="/assets/authorize.js" defer></script></body></html>''',
        # no-referrer makes browser form POSTs send Origin: null, failing our origin check.
        status_code=status, headers={**NO_STORE, 'Referrer-Policy': 'same-origin',
            'Content-Security-Policy': "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            'X-Frame-Options': 'DENY', 'X-Content-Type-Options': 'nosniff'})
    return response


class OAuth:
    def __init__(self, settings, store):
        self.settings, self.store = settings, store

    def limited(self, request, area, maximum=30, window=300):
        # Only trust proxy-derived client addresses when uvicorn is configured for the known proxy.
        ip = request.client.host if request.client else 'unknown'
        return not self.store.rate(area + ':' + digest(ip), maximum, window)

    async def resource_metadata(self, request):
        return JSONResponse({'resource': self.settings.resource,
            'authorization_servers': [self.settings.base_url], 'scopes_supported': list(OAUTH_SCOPES),
            'bearer_methods_supported': ['header'], 'resource_name': 'Resource Hub 搜索'})

    async def metadata(self, request):
        base = self.settings.base_url
        return JSONResponse({'issuer': base, 'authorization_response_iss_parameter_supported': True,
            'authorization_endpoint': base + '/oauth/authorize', 'token_endpoint': base + '/oauth/token',
            'registration_endpoint': base + '/oauth/register', 'revocation_endpoint': base + '/oauth/revoke',
            'response_types_supported': ['code'], 'grant_types_supported': ['authorization_code', 'refresh_token'],
            'token_endpoint_auth_methods_supported': ['none'], 'revocation_endpoint_auth_methods_supported': ['none'],
            'code_challenge_methods_supported': ['S256'], 'scopes_supported': list(OAUTH_SCOPES)})

    async def register(self, request):
        if self.limited(request, 'register', 10, 3600):
            return error('rate_limit_exceeded', 429)
        try:
            data = await request.json()
        except ValueError:
            return error('invalid_client_metadata')
        if not isinstance(data, dict):
            return error('invalid_client_metadata')
        redirects = data.get('redirect_uris')
        if (not isinstance(redirects, list) or not 1 <= len(redirects) <= 5
                or any(not isinstance(uri, str) or uri not in self.settings.redirect_uris for uri in redirects)):
            return error('invalid_redirect_uri')
        grants = data.get('grant_types', ['authorization_code', 'refresh_token'])
        if (data.get('token_endpoint_auth_method', 'none') != 'none'
                or data.get('response_types', ['code']) != ['code']
                or not isinstance(grants, list) or not all(isinstance(g, str) for g in grants)
                or not set(grants).issubset(
                    {'authorization_code', 'refresh_token'})):
            return error('invalid_client_metadata')
        client_id = self.store.register(redirects)
        return JSONResponse({'client_id': client_id, 'redirect_uris': redirects,
            'token_endpoint_auth_method': 'none', 'grant_types': ['authorization_code', 'refresh_token'],
            'response_types': ['code'], 'scope': ALL_OAUTH_SCOPE}, status_code=201, headers=NO_STORE)

    async def authorize_get(self, request):
        if self.limited(request, 'authorize', 60):
            return error('rate_limit_exceeded', 429)
        p = dict(request.query_params)
        # Never redirect errors to an unregistered or no longer allowlisted URI.
        if (p.get('redirect_uri') not in self.settings.redirect_uris
                or p.get('redirect_uri') not in self.store.client_redirects(p.get('client_id', ''))):
            return error('invalid_client_or_redirect_uri')
        invalid = None
        if p.get('response_type') != 'code':
            invalid = 'unsupported_response_type'
        elif p.get('resource') != self.settings.resource:
            invalid = 'invalid_target'
        else:
            try:
                p['scope'] = normalize_scopes(p.get('scope') or 'search')
            except ValueError:
                invalid = 'invalid_scope'
        if not invalid and (p.get('code_challenge_method') != 'S256'
                or not re.fullmatch(r'[A-Za-z0-9_-]{43}', p.get('code_challenge', ''))
                or len(p.get('state', '')) > 1024):
            invalid = 'invalid_request'
        if invalid:
            return self.redirect(p, error=invalid)
        ticket = self.store.ticket(p)
        log.info('OAuth ticket issued ticket=%s db=%s pid=%s', digest(ticket)[:12], self.store.path, os.getpid())
        response = login_page(ticket, scopes=p['scope'])
        response.set_cookie(authorization_cookie(ticket), ticket, max_age=600, httponly=True,
                            secure=self.settings.secure, samesite='lax', path='/oauth/authorize')
        return response

    def redirect(self, p, **values):
        return RedirectResponse(callback(p['redirect_uri'], {
            **values, 'state': p.get('state', ''), 'iss': self.settings.base_url}),
            status_code=303, headers=NO_STORE)

    async def authorize_post(self, request):
        if self.limited(request, 'login', 20):
            return error('rate_limit_exceeded', 429)
        if request.headers.get('origin', self.settings.base_url) != self.settings.base_url:
            return error('invalid_origin', 403)
        form = await request.form()
        ticket = str(form.get('ticket', ''))
        cookie = request.cookies.get(authorization_cookie(ticket), '')
        # Allow an already-open login page to finish after an application update.
        if not cookie:
            cookie = request.cookies.get('rh_authorize', '')
        log.info('OAuth login submitted ticket=%s cookie=%s action=%s db=%s pid=%s', digest(ticket)[:12] if ticket else '-', bool(cookie), form.get('action'), self.store.path, os.getpid())
        p = self.store.ticket_params(ticket)
        if not ticket or not p:
            log.warning('OAuth ticket missing ticket=%s cookie=%s db=%s pid=%s', digest(ticket)[:12] if ticket else '-', bool(cookie), self.store.path, os.getpid())
            return error('authorization_expired_or_invalid', 403,
                         '授权页面已过期或已使用，请返回 ChatGPT 重新发起连接，并在 10 分钟内完成登录')
        if not cookie or not hmac.compare_digest(ticket.encode(), cookie.encode()):
            log.warning('OAuth ticket cookie mismatch ticket=%s db=%s pid=%s', digest(ticket)[:12], self.store.path, os.getpid())
            return error('authorization_expired_or_invalid', 403,
                         '浏览器未携带此授权页面的有效 Cookie请允许本站 Cookie，返回 ChatGPT 重新连接，并在同一浏览器完成登录')
        if p['redirect_uri'] not in self.settings.redirect_uris:
            return error('authorization_expired_or_invalid', 403,
                         '授权回调地址配置已变化，请返回 ChatGPT 重新连接；如仍失败，请联系管理员检查回调配置')
        if form.get('action') == 'deny':
            with self.store.connection(True) as db:
                db.execute('DELETE FROM tickets WHERE id=?', (digest(ticket),))
            response = self.redirect(p, error='access_denied')
            response.delete_cookie(authorization_cookie(ticket), path='/oauth/authorize')
            return response
        identifier, password = str(form.get('username', '')), str(form.get('password', ''))
        if len(identifier) > 254 or len(password) > MAX_PASSWORD_LENGTH or form.get('action') != 'allow':
            return error('invalid_request')
        try:
            user = await asyncio.to_thread(self.store.login_with_identifier, identifier, password)
        except LoginRateLimited:
            return login_page(ticket, '尝试次数过多，请稍后重试', 429, scopes=p.get('scope', 'search'))
        if not user:
            return login_page(ticket, '账号或密码错误，或账号已停用', 401, scopes=p.get('scope', 'search'))
        try:
            code, p = self.store.authorize(ticket, user['id'])
        except ValueError:
            log.warning('OAuth ticket consumed or account disabled ticket=%s db=%s pid=%s', digest(ticket)[:12], self.store.path, os.getpid())
            return error('authorization_expired_or_invalid', 403,
                         '授权请求已失效或账号已停用，请返回 ChatGPT 重新连接；如仍失败，请联系管理员')
        response = self.redirect(p, code=code)
        response.delete_cookie(authorization_cookie(ticket), path='/oauth/authorize')
        log.info('OAuth login allowed ticket=%s user_id=%s db=%s pid=%s', digest(ticket)[:12], user['id'], self.store.path, os.getpid())
        return response

    async def token(self, request):
        if self.limited(request, 'token', 100):
            return error('rate_limit_exceeded', 429)
        form = await request.form()
        p = {k: str(v) for k, v in form.items()}
        client = (p.get('client_id') or '')[:8]
        log.info('OAuth token submitted grant=%s client=%s resource=%s db=%s pid=%s',
                 p.get('grant_type'), client, p.get('resource'), self.store.path, os.getpid())
        if p.get('grant_type') not in ('authorization_code', 'refresh_token'):
            log.warning('OAuth token unsupported grant=%s client=%s', p.get('grant_type'), client)
            return error('unsupported_grant_type')
        if not self.store.client_redirects(p.get('client_id', '')):
            log.warning('OAuth token invalid client=%s db=%s pid=%s', client, self.store.path, os.getpid())
            return error('invalid_client', 401)
        if p.get('resource') != self.settings.resource:
            log.warning('OAuth token invalid target client=%s resource=%s db=%s pid=%s', client, p.get('resource'), self.store.path, os.getpid())
            return error('invalid_target')
        if p.get('scope'):
            try:
                p['scope'] = normalize_scopes(p['scope'])
            except ValueError:
                log.warning('OAuth token invalid scope client=%s scope=%s', client, p.get('scope'))
                return error('invalid_scope')
        try:
            result = self.store.exchange(p, self.settings.resource)
        except ValueError as exc:
            log.warning('OAuth token rejected grant=%s client=%s reason=%s db=%s pid=%s', p.get('grant_type'), client, exc, self.store.path, os.getpid())
            return error('invalid_scope' if str(exc) == 'invalid_scope' else 'invalid_grant')
        log.info('OAuth token issued grant=%s client=%s db=%s pid=%s', p.get('grant_type'), client, self.store.path, os.getpid())
        return JSONResponse(result, headers=NO_STORE)

    async def revoke(self, request):
        if self.limited(request, 'revoke', 100):
            return error('rate_limit_exceeded', 429)
        form = await request.form()
        self.store.revoke(str(form.get('token', '')), str(form.get('client_id', '')))
        return Response(status_code=200, headers=NO_STORE)

    def routes(self):
        return [
            Route('/.well-known/oauth-protected-resource', self.resource_metadata),
            Route('/.well-known/oauth-protected-resource/mcp', self.resource_metadata),
            Route('/.well-known/oauth-authorization-server', self.metadata),
            Route('/oauth/register', self.register, methods=['POST']),
            Route('/oauth/authorize', self.authorize_get, methods=['GET']),
            Route('/oauth/authorize', self.authorize_post, methods=['POST']),
            Route('/oauth/token', self.token, methods=['POST']),
            Route('/oauth/revoke', self.revoke, methods=['POST']),
        ]
