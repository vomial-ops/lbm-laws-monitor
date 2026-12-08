#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка чешских законов (e-Sbírka) для GitHub Actions.

При изменении редакции скачивает официальный DOCX и заменяет файл в Google Drive.
"""
import html
import json
import os
import sys
import time
from datetime import datetime, timezone

import laws_monitor as lm

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(ROOT, 'state_cz.json')


def main():
    laws = [l for l in lm.load_json(os.path.join(ROOT, 'laws.json'), []) if 'e-sbirka' in (l.get('url') or '')]
    state = lm.load_json(STATE_PATH, {'items': {}, 'last_run': None})
    items = state.setdefault('items', {})
    changes = []
    updated = []
    errors = []
    checked = 0

    for law in laws:
        act = law['act']
        try:
            info = lm.sbirka_marker(law['url'])
        except Exception as e:
            errors.append(f'{act}: {type(e).__name__}')
            lm.log(f'{act}: failed {type(e).__name__}')
            continue
        checked += 1
        info.update({'url': law['url'], 'checked': datetime.now(timezone.utc).isoformat()})
        prev = items.get(act)
        if prev and prev.get('marker') != info['marker']:
            changes.append((law, prev, info))
        items[act] = info
        time.sleep(1)

    # скачивание и замена файлов в Drive для изменившихся актов
    drive_errors = []
    if changes:
        raw = os.environ.get('GOOGLE_OAUTH_JSON')
        if not raw:
            drive_errors.append('GOOGLE_OAUTH_JSON missing (env empty)')
        else:
            try:
                json.loads(raw)
                lm.log(f'oauth secret present, len={len(raw)}')
            except Exception as e:
                drive_errors.append(f'GOOGLE_OAUTH_JSON invalid JSON: {type(e).__name__}, len={len(raw)}')
        token = lm.google_access_token()
        if not token and not drive_errors:
            drive_errors.append(f'GOOGLE_OAUTH_JSON present (len={len(raw)}) but token refresh failed: {lm.LAST_OAUTH_ERROR}')
        elif token:
            lm.log('google token ok')
    for law, prev, info in changes:
        if not law.get('drive_id'):
            continue
        try:
            content = lm.sbirka_docx(law, info.get('marker'))
            if not content:
                drive_errors.append(f'{law["act"]}: download returned nothing')
            elif lm.drive_replace(law['drive_id'], content):
                updated.append(law['act'])
                lm.log(f'drive updated: {law["act"]}')
            else:
                drive_errors.append(f'{law["act"]}: drive update failed')
        except Exception as e:
            drive_errors.append(f'{law["act"]}: {type(e).__name__}: {str(e)[:120]}')
            lm.log(f'drive {law["act"]}: {type(e).__name__}')

    state['last_run'] = datetime.now(timezone.utc).isoformat()
    state['last_drive_errors'] = drive_errors
    lm.save_json(STATE_PATH, state)
    lm.log(f'checked {checked}, changes {len(changes)}, updated {len(updated)}, errors {len(errors)}')

    if changes:
        lines = [f'⚖️ <b>LBM: чешские законы обновились</b> ({len(changes)})']
        for law, prev, info in changes[:15]:
            note = '\n  📄 файл обновлён в Drive' if law['act'] in updated else ''
            lines.append(f'• <b>{law["act"]}</b> — {html.escape(str(law.get("title") or ""))[:80]}\n'
                         f'  было: {html.escape(prev.get("label", "?"))}\n'
                         f'  стало: {html.escape(info.get("label", "?"))}\n'
                         f'  {html.escape(info.get("url", ""))}{note}')
        lm.tg_send('\n'.join(lines))

    if errors:
        lm.log('errors: ' + '; '.join(errors[:10]))

    if os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch':
        msg = f'✅ LBM CZ: проверено {checked} актов, изменений {len(changes)}, файлов обновлено {len(updated)}'
        if drive_errors:
            msg += '\n⚠️ ' + drive_errors[0]
        ok = lm.tg_send(msg)
        lm.log(f'heartbeat sent: {ok}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
