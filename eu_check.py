#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка консолидированных версий EU-актов (для GitHub Actions).

Запускается в GitHub Actions, потому что с Fly publications.europa.eu недоступен.
Сравнивает последнюю консолидированную версию каждого CELEX с сохранённым state
и присылает изменения в Telegram.
"""
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
LAWS_PATH = os.path.join(ROOT, 'laws.json')
STATE_PATH = os.path.join(ROOT, 'state_eu.json')
SPARQL = 'https://publications.europa.eu/webapi/rdf/sparql'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')


def log(msg):
    print(f'[{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z] {msg}', flush=True)


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    return default


def save_json(path, obj):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def celex_prefix(url):
    m = re.search(r'CELEX:(?:\d|0)(\d{4})([A-Z]+)(\d{4})', url or '')
    if not m:
        return None
    year, typ, num = m.groups()
    return f'0{year}{typ}{num}-'


def sparql(query, timeout=90):
    data = urllib.parse.urlencode({'query': query}).encode()
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(SPARQL, data=data, headers={
                'Accept': 'application/sparql-results+json',
                'Content-Type': 'application/x-www-form-urlencoded',
                'User-Agent': UA,
            })
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            last = e
            time.sleep(5 * (attempt + 1))
    raise last


def tg_send(text):
    token = os.environ.get('TELEGRAM_BOT_TOKEN')
    chat = os.environ.get('TELEGRAM_CHAT_ID')
    if not token or not chat:
        log('telegram not configured, skipping')
        return False
    payload = urllib.parse.urlencode({
        'chat_id': chat, 'text': text, 'parse_mode': 'HTML',
        'disable_web_page_preview': 'true',
    }).encode()
    try:
        req = urllib.request.Request(f'https://api.telegram.org/bot{token}/sendMessage', data=payload)
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status == 200
    except Exception as e:
        log(f'telegram error: {type(e).__name__}')
        return False


def main():
    laws = [l for l in load_json(LAWS_PATH, []) if 'eur-lex' in (l.get('url') or '')]
    state = load_json(STATE_PATH, {'items': {}, 'last_run': None})
    items = state.setdefault('items', {})
    changes = []
    checked = 0
    errors = []

    for law in laws:
        act = law['act']
        prefix = celex_prefix(law['url'])
        if not prefix:
            continue
        query = (
            'PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>\n'
            'SELECT (MAX(?id) AS ?latest) WHERE {\n'
            '  ?v cdm:resource_legal_id_celex ?id .\n'
            f'  FILTER(STRSTARTS(STR(?id), "{prefix}"))\n'
            '}'
        )
        try:
            d = sparql(query)
        except Exception as e:
            errors.append(f'{act}: {type(e).__name__}')
            log(f'{act}: failed {type(e).__name__}')
            continue
        bindings = d.get('results', {}).get('bindings', [])
        latest = bindings[0].get('latest', {}).get('value', '') if bindings else ''
        marker = latest or 'none'
        if latest:
            m = re.search(r'-(\d{4})(\d{2})(\d{2})', latest)
            label = f'консолидированная версия от {m.group(1)}-{m.group(2)}-{m.group(3)}' if m else latest
        else:
            label = 'консолидированных версий нет'
        info = {'marker': marker, 'label': label, 'url': law['url'],
                'checked': datetime.now(timezone.utc).isoformat()}
        prev = items.get(act)
        if prev and prev.get('marker') != marker:
            changes.append((law, prev, info))
        items[act] = info
        checked += 1
        time.sleep(1)

    state['last_run'] = datetime.now(timezone.utc).isoformat()
    save_json(STATE_PATH, state)
    log(f'checked {checked}, changes {len(changes)}, errors {len(errors)}')

    planned = (os.environ.get('GITHUB_EVENT_NAME') == 'schedule'
               or os.environ.get('TRIGGER') == 'cloudflare')
    source = '⏱ плановый' if planned else '🖐 ручной'
    if changes:
        lines = [f'⚖️ <b>LBM: EU-законы обновились</b> ({len(changes)}) · {source}']
        for law, prev, info in changes[:15]:
            lines.append(f'• <b>{law["act"]}</b> — {html.escape(str(law.get("title") or ""))[:80]}\n'
                         f'  было: {html.escape(prev.get("label", "?"))}\n'
                         f'  стало: {html.escape(info.get("label", "?"))}\n'
                         f'  {html.escape(info.get("url", ""))}')
        tg_send('\n'.join(lines))

    if errors:
        log('errors: ' + '; '.join(errors[:10]))

    # контрольное сообщение при ручном запуске: подтверждает, что секреты Telegram работают
    if os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch':
        ok = tg_send(f'✅ LBM EU: проверено {checked} актов, изменений {len(changes)}, ошибок {len(errors)} · {source}')
        log(f'heartbeat sent: {ok}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
