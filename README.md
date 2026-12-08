# LBM: мониторинг законов Bio-LNG

Ежедневная проверка новых редакций законов из реестра LBM.

## Где что

| Что | Где |
|---|---|
| Дашборд | https://lbm-laws.fly.dev (логин/пароль в `.secrets.local`) |
| Приложение Fly | `lbm-laws`, регион fra, том `lbm_data` |
| Telegram | бот **@LBM_Group_bot**, chat_id в `.secrets.local` |
| Расписание | ежедневно 08:00 МСК (`RUN_AT`) |
| Источник реестра | Google Drive, папка «zakony» → `BioLNG_Law_Files_Register_CZ_2026-11_V01_RU.xlsx` |
| Реестр в коде | `laws.json` (98 строк, 97 уникальных актов) |

## Что проверяется

- **e-Sbírka (79 актов)** — JSON API `e-sbirka.gov.cz/sbr-cache/dokumenty-sbirky/<path>`;
  маркер = `datumUcinnostiZneniOd | typZneni | номера новелл`.
- **EUR-Lex (18 актов)** — консолидированные версии через SPARQL
  `publications.europa.eu/webapi/rdf/sparql`; маркер = максимальный CELEX
  консолидированной версии (`0YYYYTNNNN-YYYYMMDD`).
- **ČSN (1)** — ручная проверка.

## Основная схема: GitHub Actions (CZ + EU + Drive)

Всё считается в репозитории `vomial-ops/lbm-laws-monitor`, workflow
`.github/workflows/eu-check.yml` («LBM laws check»), ежедневно 08:00 МСК
+ ручной запуск:

- `cz_check.py` — 79 чешских актов (e-Sbírka), state `state_cz.json`;
- `eu_check.py` — 17 EU-актов (EUR-Lex), state `state_eu.json`;
- при изменении чешской редакции: скачивается официальный DOCX и
  **перезаписывается файл в Google Drive** (папка «zakony», ID сохраняется);
- секреты репозитория: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`,
  `GOOGLE_OAUTH_JSON`.

Проверено 2026-12-08: CZ 78 уникальных актов за ~4 мин, EU 17, heartbeat
в @LBM_Group_bot, state коммитится.

## EU-проверка в GitHub Actions (история)

С Fly `publications.europa.eu` недоступен, а Cloudflare Worker ЕС банит (Error 1010).
Поэтому 18 EU-актов проверяются из **GitHub Actions**:

- репозиторий: `vomial-ops/lbm-laws-monitor`;
- workflow: `.github/workflows/eu-check.yml`, ежедневно 08:00 МСК + ручной запуск;
- скрипт: `eu_check.py`, state: `state_eu.json` (коммитится обратно);
- уведомления: Telegram-секреты репозитория `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.

## Схема с прокси (устарело, оставлено для истории)

С Fly сервер `publications.europa.eu` **недоступен** (таймауты даже по HTTP).
Поэтому EUR-Lex-запросы идут через Cloudflare Worker:

```
Fly (lbm-laws) → https://eurlex-proxy.m-volkov.workers.dev → publications.europa.eu
```

Воркер: `~/tools/site-tools/eurlex-proxy` (deploy: `npx wrangler deploy`).
Free plan: 100 000 запросов/день, нам нужно ~20–30.

## Поведение

- Первый прогон фиксирует текущие редакции как базу и шлёт сводку.
- Дальше уведомление — **только при изменении** маркера.
- Сетевой сбой EUR-Lex **не считается изменением**: прежний маркер сохраняется.
- EU-проверка ограничена по времени (180 с), чтобы прогон не зависал.
- Тихий режим: секрет `LBM_QUIET=1` подавляет уведомления (использовался при
  восстановлении маркеров).

## Ручные команды

```bash
# запустить проверку
curl -X POST -H "x-run-token: <RUN_TOKEN>" https://lbm-laws.fly.dev/api/run

# статус
curl https://lbm-laws.fly.dev/api/status

# логи
flyctl logs --app lbm-laws
```

## Секреты (Fly)

`flyctl secrets import --app lbm-laws < .secrets.local`:
`DASH_USER`, `DASH_PASS`, `RUN_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
Опционально: `LBM_QUIET`, `GOOGLE_SA_B64` / OAuth для записи в Drive.

## Известные ограничения

- Ключи сервисных аккаунтов Google запрещены политикой организации
  (`constraints/iam.disableServiceAccountKeyCreation`) — для записи в Drive
  используется OAuth-клиент (Desktop), см. ниже.
- Запись новых редакций в папку «zakony» (с заменой файла) — в разработке;
  нужен `~/lbm-oauth.json` (OAuth client, Desktop app, проект `ares-enrichment`).
- Скачивание официального текста: e-Sbírka —
  `/sbr-cache/dokumenty-sbirky/<path>/<date>/odkazy-ke-stazeni` → `dokumentId`;
  файл: `/sbr-cache/stahni/informativni-zneni/<dokumentId>/DOCX`.
