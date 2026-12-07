#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Дашборд + ежедневная проверка законов LBM."""
import base64
import html
import json
import os
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

import laws_monitor as lm

APP_TZ = ZoneInfo('Europe/Moscow')
RUN_AT = os.environ.get('RUN_AT', '08:00')
DASH_USER = os.environ.get('DASH_USER', 'admin')
DASH_PASS = os.environ.get('DASH_PASS', '')
RUN_TOKEN = os.environ.get('RUN_TOKEN', '')

app = FastAPI(title='LBM laws monitor')
_lock = threading.Lock()
_last = {'at': None, 'result': None, 'running': False}


def auth_ok(request: Request):
    if not DASH_PASS:
        return True
    h = request.headers.get('authorization', '')
    if not h.startswith('Basic '):
        return False
    try:
        u, p = base64.b64decode(h[6:]).decode().split(':', 1)
    except Exception:
        return False
    return u == DASH_USER and p == DASH_PASS


def execute():
    with _lock:
        if _last['running']:
            return {'status': 'already_running'}
        _last['running'] = True
        _last['at'] = datetime.now(APP_TZ).isoformat()
    try:
        res = lm.run()
        _last['result'] = f"checked {res['checked']}, changes {res['changes']}"
    except Exception as e:
        _last['result'] = f'error: {type(e).__name__}'
        lm.log(f'run error: {type(e).__name__}: {e}')
    finally:
        _last['running'] = False
    return {'status': _last['result']}


def scheduler_loop():
    last_day = None
    while True:
        now = datetime.now(APP_TZ)
        if now.strftime('%H:%M') == RUN_AT and now.date() != last_day:
            last_day = now.date()
            execute()
        time.sleep(30)


@app.on_event('startup')
def start_scheduler():
    threading.Thread(target=scheduler_loop, daemon=True).start()


@app.get('/', response_class=HTMLResponse)
def index(request: Request):
    if not auth_ok(request):
        return PlainTextResponse('auth required', status_code=401,
                                 headers={'WWW-Authenticate': 'Basic realm="lbm-laws"'})
    laws = lm.load_json(lm.LAWS_PATH, [])
    state = lm.load_json(lm.STATE_PATH, {})
    items = state.get('items', {})
    trs = []
    for law in laws:
        info = items.get(law['act'], {})
        label = info.get('label', '—')
        checked = (info.get('checked') or '—')[:19]
        trs.append(
            f'<tr><td><b>{html.escape(law["act"])}</b></td>'
            f'<td>{html.escape(str(law.get("title") or ""))}</td>'
            f'<td>{html.escape(str(law.get("area") or ""))}</td>'
            f'<td>{html.escape(str(label))}</td>'
            f'<td>{html.escape(checked)}</td>'
            f'<td><a href="{html.escape(law.get("url") or "")}" target="_blank">источник</a></td></tr>')
    body = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LBM: законы</title>
<style>body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:24px;color:#222}}
table{{border-collapse:collapse;width:100%;font-size:13px}}td,th{{border-bottom:1px solid #eee;padding:6px;vertical-align:top;text-align:left}}
th{{position:sticky;top:0;background:#fff}}a{{color:#0b57d0}}
.kpi{{display:flex;gap:20px;margin:12px 0 20px}}.kpi div{{background:#f6f8fa;padding:10px 16px;border-radius:8px}}</style></head><body>
<h2>Bio-LNG: мониторинг законов</h2>
<div class="kpi">
 <div>Актов: <b>{len(laws)}</b></div>
 <div>Под контролем: <b>{len(items)}</b></div>
 <div>Последняя проверка: <b>{html.escape((state.get("last_run") or "—")[:19])}</b></div>
 <div>Статус: <b>{html.escape(str(_last.get("result") or "—"))}</b></div>
</div>
<p>Ежедневная проверка в {RUN_AT} МСК. <button onclick="runNow()">Проверить сейчас</button> <span id="msg"></span></p>
<table><thead><tr><th>Акт</th><th>Название</th><th>Блок</th><th>Текущая редакция</th><th>Проверено</th><th>Ссылка</th></tr></thead>
<tbody>{''.join(trs)}</tbody></table>
<script>
async function runNow(){{
  document.getElementById('msg').textContent='проверка...';
  const r=await fetch('/api/run',{{method:'POST'}}); const j=await r.json();
  document.getElementById('msg').textContent=JSON.stringify(j);
}}
</script></body></html>"""
    return HTMLResponse(body)


@app.get('/api/status')
def status():
    return JSONResponse({'last': _last, 'state': lm.load_json(lm.STATE_PATH, {})})


@app.post('/api/run')
def api_run(request: Request):
    if RUN_TOKEN and request.headers.get('x-run-token') != RUN_TOKEN:
        return JSONResponse({'error': 'forbidden'}, status_code=403)
    threading.Thread(target=execute, daemon=True).start()
    return JSONResponse({'status': 'started'})


@app.get('/healthz')
def healthz():
    return PlainTextResponse('ok')
