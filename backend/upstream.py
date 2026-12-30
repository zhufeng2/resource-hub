"""PanSou adapter. The shared upstream credential never leaves this process."""
import asyncio
import os
import re
import time
from urllib.parse import urlsplit

import httpx

from .errors import SearchFailure
from .service import checkable_url


class Upstream:
    def __init__(self):
        self.base = os.getenv('PANSOU_BASE_URL', '').rstrip('/')
        parts = urlsplit(self.base)
        if (not parts.hostname or parts.username or parts.password or parts.query or parts.fragment
                or parts.scheme not in ('https', 'http')
                or (parts.scheme == 'http' and os.getenv('PANSOU_ALLOW_HTTP') != 'true')):
            raise ValueError('请配置 PANSOU_BASE_URL；需使用 HTTPS，内部 HTTP 需设置 PANSOU_ALLOW_HTTP=true')
        self._token = ''
        self._expires = 0
        self._lock = asyncio.Lock()

    async def fetch(self, method, path, *, timeout, **kwargs):
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            async with client.stream(method, self.base + path, **kwargs) as response:
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > 4_000_000:
                        raise ValueError('response too large')
                headers = {k: v for k, v in response.headers.items()
                           if k not in ('content-encoding', 'content-length')}
                return httpx.Response(response.status_code, headers=headers,
                                      content=bytes(content), request=response.request)

    async def token(self, force=False):
        fixed = os.getenv('PANSOU_API_TOKEN', '').strip()
        if fixed:
            return fixed
        async with self._lock:
            if not force and self._token and self._expires > time.time():
                return self._token
            username, password = os.getenv('PANSOU_USERNAME'), os.getenv('PANSOU_PASSWORD')
            if not username or not password:
                raise SearchFailure('搜索服务尚未配置，请联系管理员。')
            response = await self.fetch('POST', '/api/auth/login', timeout=15,
                                        json={'username': username, 'password': password})
            response.raise_for_status()
            data = response.json()
            data = data.get('data', data) if isinstance(data, dict) else {}
            token = data.get('token') if isinstance(data, dict) else None
            if not isinstance(token, str) or not token:
                raise SearchFailure('搜索服务认证失败，请联系管理员。')
            self._token, self._expires = token, time.time() + 1200
            return token

    async def request(self, path, payload=None, *, method='POST', timeout=30, raw=False):
        if not path.startswith('/') or path.startswith('//'):
            raise ValueError('无效接口地址')
        deadline = asyncio.get_running_loop().time() + timeout

        async def _execute():
            for attempt in range(2):
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                token = await self.token(force=bool(attempt))
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                response = await self.fetch(method, path, timeout=remaining, json=payload,
                                            headers={'Authorization': 'Bearer ' + token})
                if response.status_code == 401 and attempt == 0 and not os.getenv('PANSOU_API_TOKEN'):
                    continue
                if raw:
                    return response
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    raise ValueError('invalid response')
                return data

        try:
            return await asyncio.wait_for(_execute(), timeout=timeout)
        except (httpx.HTTPError, ValueError, asyncio.TimeoutError) as exc:
            raise SearchFailure('搜索源暂时不可用，请稍后重试。') from exc

    async def catalog(self):
        data = await self.request('/api/health', method='GET', timeout=10)
        if 'data' in data:
            data = data['data']
        if not isinstance(data, dict):
            raise SearchFailure('搜索源返回格式异常，请稍后重试。')
        out = {}
        for key in ('plugins', 'channels'):
            values = data.get(key, [])
            if not isinstance(values, list):
                raise SearchFailure('搜索源返回格式异常，请稍后重试。')
            out[key] = [x for x in values[:100] if isinstance(x, str) and
                        re.fullmatch(r'[\w@.-]{1,80}', x)]
        return out

    @staticmethod
    def normalize(data):
        if 'code' in data and data['code'] not in (0, 200, '0', '200', 'SUCCESS'):
            raise SearchFailure('搜索源未能完成搜索，本次不扣额度。')
        if 'data' in data:
            data = data['data']
        if not isinstance(data, dict):
            raise SearchFailure('搜索结果格式异常，本次不扣额度。')
        groups = data.get('merged_by_type')
        if groups is None and data.get('total') == 0:
            groups = {}
        if not isinstance(groups, dict):
            raise SearchFailure('搜索结果格式异常，本次不扣额度。')
        if 'quark' in groups and not isinstance(groups['quark'], list):
            raise SearchFailure('搜索结果格式异常，本次不扣额度。')
        rows, seen = [], set()
        for cloud, items in groups.items():
            if cloud != 'quark' or not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                url = str(item.get('url') or '').split('|')[0]
                if (url in seen or len(url) > 4096 or
                        not checkable_url(url, 'quark')):
                    continue
                seen.add(url)
                rows.append({'title': str(item.get('note') or item.get('title') or '未命名资源')[:1000],
                             'url': url, 'cloud_type': cloud, 'password': str(item.get('password') or '')[:128],
                             'source': str(item.get('source') or '')[:160], 'datetime': str(item.get('datetime') or '')[:80]})
        return {'results': rows[:200], 'matched_count': len(rows), 'truncated': len(rows) > 200,
                'completeness': 'final' if data.get('is_final') else 'unknown',
                'verification': '链接有效性及文件内容未核验。'}

    async def search(self, query, timeout, options=None):
        options = options or {}
        payload = {'kw': query, 'res': 'merge', 'src': options.get('src', 'all'),
                   'cloud_types': ['quark'], 'refresh': options.get('refresh', False)}
        for key in ('channels', 'plugins'):
            if options.get(key):
                payload[key] = options[key]
        return self.normalize(await self.request('/api/search', payload, timeout=timeout + 10))

    async def check_links(self, items):
        response = await self.request('/api/check/links', {'items': items}, timeout=25)
        payload = response['data'] if 'data' in response else response
        result = payload.get('results') if isinstance(payload, dict) else None
        if not isinstance(result, list) or len(result) != len(items) or any(not isinstance(r, dict) for r in result):
            raise SearchFailure('暂时无法检测链接。')
        return [{'state': str(r.get('state', 'unknown')), 'summary': str(r.get('summary') or '')[:160]} for r in result]
