#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Мониторинг новых редакций законов Bio-LNG (реестр LBM).

Источники:
  e-sbirka.gov.cz — JSON API (дата актуальной редакции + новелы)
  EUR-Lex — консолидированные версии через SPARQL publications.europa.eu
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
DATA_DIR = os.environ.get('LBM_DATA_DIR', os.path.join(ROOT, 'data'))
os.makedirs(DATA_DIR, exist_ok=True)
STATE_PATH = os.path.join(DATA_DIR, 'state.json')
LAWS_PATH = os.path.join(ROOT, 'laws.json')
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
# с Fly publications.europa.eu недоступен — ходим через свой Cloudflare Worker
SPARQL = 'https://eurlex-proxy.m-volkov.workers.dev'
SBIRKA_API = 'https://e-sbirka.gov.cz/sbr-cache/dokumenty-sbirky/'
SLEEP = float(os.environ.get('LBM_SLEEP', '1.0'))


def log(msg):
    print(f'[{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z] {msg}', flush=True)


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    return default


def save_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def http_json(url, data=None, headers=None, tries=3, timeout=60):
    h = {'User-Agent': UA}
    if headers:
        h.update(headers)
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            last = e
            if attempt < tries - 1:
                time.sleep(3 * (attempt + 1))
    raise last


def sbirka_marker(url):
    path = urllib.parse.urlparse(url).path  # /sb/1988/44
    api = SBIRKA_API + urllib.parse.quote(path, safe='')
    d = http_json(api)
    novely = [n.get('kodDokumentuSbirky', '') for n in (d.get('novely') or [])]
    date = d.get('datumUcinnostiZneniOd') or ''
    marker = '|'.join([str(date), str(d.get('typZneni', '')), ';'.join(novely)])
    label = f"от {date}" + (f" ({', '.join(novely)})" if novely else ' (без новел)')
    return {'marker': marker, 'label': label, 'title': d.get('nazev') or d.get('zkracenaCitace') or ''}


def celex_consolidated_prefix(url):
    m = re.search(r'CELEX:(?:\d|0)(\d{4})([A-Z]+)(\d{4})', url)
    if not m:
        return None
    year, typ, num = m.groups()
    return f'0{year}{typ}{num}-'


def eurlex_markers(laws, max_seconds=180):
    """SPARQL батчами: последняя консолидированная версия для каждого CELEX."""
    prefixes = {}
    for law in laws:
        p = celex_consolidated_prefix(law['url'])
        if p:
            prefixes[p] = law['act']
    if not prefixes:
        return {}
    out = {}
    pairs = list(prefixes.items())
    consecutive_failures = 0
    deadline = time.time() + max_seconds
    for start in range(0, len(pairs), 6):
        if consecutive_failures >= 3 or time.time() > deadline:
            log('eurlex: time budget exhausted, stopping EU checks for this run')
            break
        chunk = pairs[start:start + 6]
        vals = ' '.join('"%s"' % p for p, _ in chunk)
        query = (
            'PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>\n'
            'SELECT ?p (MAX(?id) AS ?latest) WHERE {\n'
            f'  VALUES ?p {{ {vals} }}\n'
            '  ?v cdm:resource_legal_id_celex ?id .\n'
            '  FILTER(STRSTARTS(STR(?id), ?p))\n'
            '} GROUP BY ?p'
        )
        qurl = SPARQL + '?' + urllib.parse.urlencode({'query': query})
        d = None
        for attempt in range(2):
            try:
                d = http_json(qurl, headers={
                    'Accept': 'application/sparql-results+json',
                }, timeout=25, tries=1)
                break
            except Exception as e:
                log(f'eurlex chunk {start} attempt {attempt + 1} failed: {type(e).__name__}')
                time.sleep(3)
        if not d:
            # батч не прошёл — пробуем каждый акт отдельно
            for p, act in chunk:
                got = False
                q1 = (
                    'PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>\n'
                    'SELECT (MAX(?id) AS ?latest) WHERE {\n'
                    f'  ?v cdm:resource_legal_id_celex ?id .\n'
                    f'  FILTER(STRSTARTS(STR(?id), "{p}"))\n'
                    '}'
                )
                try:
                    dd = http_json(SPARQL + '?' + urllib.parse.urlencode({'query': q1}), headers={
                        'Accept': 'application/sparql-results+json',
                    }, timeout=15, tries=1)
                    b0 = (dd.get('results', {}).get('bindings') or [{}])[0]
                    latest = b0.get('latest', {}).get('value', '')
                    if latest:
                        m = re.search(r'-(\d{4})(\d{2})(\d{2})', latest)
                        date = f'{m.group(1)}-{m.group(2)}-{m.group(3)}' if m else latest
                        out[act] = {'marker': latest, 'label': f'консолидированная версия от {date}', 'title': ''}
                    else:
                        out[act] = {'marker': 'none', 'label': 'консолидированных версий нет', 'title': ''}
                    got = True
                except Exception as e:
                    log(f'eurlex single {act} failed: {type(e).__name__}')
                if not got:
                    log(f'eurlex single {act}: no data (kept previous)')
                    consecutive_failures += 1
                else:
                    consecutive_failures = 0
                time.sleep(1)
            continue
        chunk_ok = set()
        for b in d.get('results', {}).get('bindings', []):
            p = b.get('p', {}).get('value', '')
            latest = b.get('latest', {}).get('value', '')
            act = prefixes.get(p)
            if act and latest:
                m = re.search(r'-(\d{4})(\d{2})(\d{2})', latest)
                date = f'{m.group(1)}-{m.group(2)}-{m.group(3)}' if m else latest
                out[act] = {'marker': latest, 'label': f'консолидированная версия от {date}', 'title': ''}
        # успешный ответ без записи = консолидаций действительно нет
        for p, act in chunk:
            if act not in out:
                out[act] = {'marker': 'none', 'label': 'консолидированных версий нет', 'title': ''}
        consecutive_failures = 0
        time.sleep(2)
    return out


def tg_send(text):
    if os.environ.get('LBM_QUIET') == '1':
        log('quiet mode: notification suppressed')
        return True
    token = os.environ.get('TELEGRAM_BOT_TOKEN')
    chat = os.environ.get('TELEGRAM_CHAT_ID')
    if not token or not chat:
        log('telegram not configured')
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


def run(mode='check'):
    laws = load_json(LAWS_PATH, [])
    state = load_json(STATE_PATH, {'items': {}, 'last_run': None, 'first_run': None})
    items = state.setdefault('items', {})
    first_run = not items

    sbirka = [l for l in laws if 'e-sbirka' in (l.get('url') or '')]
    eurlex = [l for l in laws if 'eur-lex' in (l.get('url') or '')]
    other = [l for l in laws if l not in sbirka and l not in eurlex]

    checked = 0
    errors = []
    changes = []

    for law in sbirka:
        act = law['act']
        try:
            info = sbirka_marker(law['url'])
        except Exception as e:
            errors.append(f'{act}: {type(e).__name__}')
            continue
        checked += 1
        prev = items.get(act)
        info.update({'url': law['url'], 'checked': datetime.now(timezone.utc).isoformat(),
                     'status': law.get('status', ''), 'area': law.get('area', '')})
        if prev and prev.get('marker') != info['marker']:
            changes.append((law, prev, info))
        items[act] = info
        time.sleep(SLEEP)

    eu_info = {}
    try:
        eu_info = eurlex_markers(eurlex, max_seconds=180)
    except Exception as e:
        errors.append(f'EUR-Lex: {type(e).__name__}')
    for law in eurlex:
        act = law['act']
        info = eu_info.get(act)
        if not info:
            # сетевой сбой: не трогаем прежний маркер, чтобы не слать ложное «обновление»
            errors.append(f'{act}: EUR-Lex no data (kept previous)')
            continue
        checked += 1
        info.update({'url': law['url'], 'checked': datetime.now(timezone.utc).isoformat(),
                     'status': law.get('status', ''), 'area': law.get('area', '')})
        prev = items.get(act)
        if prev and prev.get('marker') != info['marker']:
            changes.append((law, prev, info))
        items[act] = info

    for law in other:
        items.setdefault(law['act'], {'marker': 'manual', 'label': 'ручная проверка', 'url': law['url'],
                                      'checked': None, 'status': law.get('status', ''), 'area': law.get('area', '')})

    state['last_run'] = datetime.now(timezone.utc).isoformat()
    if first_run:
        state['first_run'] = state['last_run']
    save_json(STATE_PATH, state)
    log(f'checked {checked}, changes {len(changes)}, errors {len(errors)}')

    if changes:
        lines = [f'⚖️ <b>LBM: обновления законов</b> ({len(changes)})']
        for law, prev, info in changes[:20]:
            lines.append(f'• <b>{law["act"]}</b> — {html.escape(str(law.get("title") or ""))[:80]}\n'
                         f'  было: {html.escape(prev.get("label", "?"))}\n'
                         f'  стало: {html.escape(info.get("label", "?"))}\n'
                         f'  {html.escape(info.get("url", ""))}')
        tg_send('\n'.join(lines))
    elif first_run:
        tg_send(f'⚖️ <b>LBM: законы</b>\nВзято на контроль: {len(items)} актов. '
                f'Текущие редакции зафиксированы, дальше буду писать только об изменениях.')

    return {'checked': checked, 'changes': len(changes), 'errors': errors[:10]}


if __name__ == '__main__':
    res = run()
    print(json.dumps(res, ensure_ascii=False))
