#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Поиск новых актов в e-Sbírka по ключевым словам.

Присылает в Telegram найденные акты, которых нет в реестре, с кнопками
«Добавить» / «Пропустить». Добавление запускает workflow через бота.
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, timedelta

import laws_monitor as lm

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(ROOT, 'state_new.json')
SEARCH_URL = 'https://e-sbirka.gov.cz/sbr-cache/jednoducha-vyhledavani'

KEYWORDS = [
    'biometan', 'biomethan', 'bioplyn', 'bioplynová stanice',
    'digestát', 'digestate', 'kejda', 'hnůj', 'hnojiva',
    'OZE', 'obnovitelné zdroje', 'methan', 'plynovod', 'plynárenství',
]

LOOKBACK_DAYS = int(os.environ.get('LOOKBACK_DAYS', '30'))
MAX_MESSAGES = 10


def search(keyword):
    payload = json.dumps({'fulltext': keyword}).encode()
    req = urllib.request.Request(SEARCH_URL, data=payload, headers={
        'User-Agent': lm.UA,
        'Accept': 'application/json',
        'Content-Type': 'application/json',
    }, method='POST')
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r).get('seznam', [])


def tg_send_with_buttons(act, title, url):
    token = os.environ.get('TELEGRAM_BOT_TOKEN')
    chat = os.environ.get('TELEGRAM_CHAT_ID')
    if not token or not chat:
        return False
    text = (f'🆕 <b>Новый акт:</b> {act}\n{title[:250]}\n{url}')
    markup = json.dumps({'inline_keyboard': [[
        {'text': '✅ Добавить в базу', 'callback_data': f'add:{act}'},
        {'text': '⏭ Пропустить', 'callback_data': f'skip:{act}'},
    ]]})
    payload = urllib.parse.urlencode({
        'chat_id': chat, 'text': text, 'parse_mode': 'HTML',
        'disable_web_page_preview': 'true', 'reply_markup': markup,
    }).encode()
    try:
        req = urllib.request.Request(f'https://api.telegram.org/bot{token}/sendMessage', data=payload)
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200
    except Exception as e:
        lm.log(f'tg button send error: {type(e).__name__}')
        return False


def main():
    laws = lm.load_json(os.path.join(ROOT, 'laws.json'), [])
    known = {l['act'] for l in laws}
    state = lm.load_json(STATE_PATH, {'sent': {}})
    sent = state.setdefault('sent', {})
    cutoff = (date.today() - timedelta(days=LOOKBACK_DAYS)).isoformat()

    found = {}
    for kw in KEYWORDS:
        try:
            items = search(kw)
        except Exception as e:
            lm.log(f'search {kw}: {type(e).__name__}')
            continue
        for it in items:
            raw = (it.get('kodDokumentuSbirky') or '').replace(' Sb.', '').strip()
            m = re.match(r'^(\d+/\d{4})$', raw)
            if not m:
                continue
            act = m.group(1)
            datum = it.get('datum') or ''
            if datum < cutoff or act in known or act in sent:
                continue
            path = it.get('staleUrl') or ''
            parts = path.split('/')
            url = 'https://e-sbirka.gov.cz/' + '/'.join(parts[1:4]) if len(parts) >= 4 else ''
            found.setdefault(act, {'act': act, 'title': it.get('nazev', ''), 'url': url})

    lm.log(f'new acts found: {len(found)} (cutoff {cutoff})')
    if not found:
        return 0

    sent_count = 0
    for act, info in sorted(found.items())[:MAX_MESSAGES]:
        if tg_send_with_buttons(act, info['title'], info['url']):
            sent[act] = date.today().isoformat()
            sent_count += 1
        else:
            break

    state['last_run'] = date.today().isoformat()
    lm.save_json(STATE_PATH, state)
    lm.log(f'sent {sent_count} new-act messages')
    return 0


if __name__ == '__main__':
    sys.exit(main())
