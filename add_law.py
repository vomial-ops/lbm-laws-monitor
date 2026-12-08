#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Добавить новый закон в реестр (запускается из GitHub Actions / бота).

Использование: python add_law.py --act 123/2026 --url https://e-sbirka.gov.cz/sb/2026/123 [--title "..."]
"""
import argparse
import json
import os
import re
import sys
import urllib.request

import laws_monitor as lm

FOLDER_ID = '1Q3cKwIGCZHd4FLGjfpfaT6N65b0OV7G1'
MIME_DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


def drive_create(name, content):
    token = lm.google_access_token()
    if not token:
        raise RuntimeError('no oauth token')
    boundary = 'lbm_boundary_7f3a'
    meta = json.dumps({'name': name, 'parents': [FOLDER_ID]}).encode()
    body = (b'--' + boundary.encode() + b'\r\n'
            b'Content-Type: application/json; charset=UTF-8\r\n\r\n' + meta +
            b'\r\n--' + boundary.encode() + b'\r\n'
            b'Content-Type: ' + MIME_DOCX.encode() + b'\r\n\r\n' + content +
            b'\r\n--' + boundary.encode() + b'--')
    url = ('https://www.googleapis.com/upload/drive/v3/files'
           '?uploadType=multipart&supportsAllDrives=true&fields=id,name')
    req = urllib.request.Request(url, data=body, method='POST', headers={
        'Authorization': 'Bearer ' + token,
        'Content-Type': 'multipart/related; boundary=' + boundary,
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--act', required=True)
    ap.add_argument('--url', default='')
    ap.add_argument('--title', default='')
    args = ap.parse_args()

    if not args.url:
        m = re.match(r'^(\d+)/(\d{4})$', args.act.strip())
        if m:
            args.url = f'https://e-sbirka.gov.cz/sb/{m.group(2)}/{int(m.group(1))}'
    if not args.url:
        lm.tg_send(f'⚠️ Не понял ссылку для {args.act}: укажите номер вида 123/2026 или полную ссылку')
        return 1

    laws = lm.load_json('laws.json', [])
    if any(l['act'] == args.act for l in laws):
        msg = f'{args.act} уже есть в реестре'
        lm.log(msg)
        lm.tg_send('ℹ️ ' + msg)
        return 0

    law = {'act': args.act, 'file': '', 'title': args.title, 'area': '',
           'priority': '', 'status': 'added via bot', 'url': args.url}
    laws.append(law)
    with open('laws.json', 'w', encoding='utf-8') as f:
        json.dump(laws, f, ensure_ascii=False, indent=1)

    detail = ''
    try:
        if 'e-sbirka' in args.url:
            info = lm.sbirka_marker(args.url)
            content = lm.sbirka_docx(law, info['marker'])
            if content:
                name = args.act.replace('/', '-') + '_Sb.docx'
                created = drive_create(name, content)
                law['drive_id'] = created.get('id', '')
                detail = f"\n📄 создан файл в Drive: {created.get('name')} ({len(content)} байт)"
                lm.log(f'created {created.get("id")}')
            else:
                detail = '\n⚠️ DOCX не скачался'
        else:
            detail = '\nℹ️ не e-Sbírka: файл не скачивался'
    except Exception as e:
        detail = f'\n⚠️ {type(e).__name__}: {str(e)[:120]}'
        lm.log(f'add_law error: {detail}')

    with open('laws.json', 'w', encoding='utf-8') as f:
        json.dump(laws, f, ensure_ascii=False, indent=1)

    lm.tg_send(f'✅ Добавлен закон <b>{args.act}</b>\n{args.url}{detail}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
