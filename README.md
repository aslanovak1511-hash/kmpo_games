# День открытых дверей — геймифицированная PWA

Мобильное веб-приложение (PWA) для проведения Дня открытых дверей колледжа
Президентской академии: участник проходит 5 станций, собирает коды и получает
мерч. Персональные данные не собираются — только `ticket_code`, `session_id`,
визиты и временные метки.

## Стек

- Python 3.11+, FastAPI, Uvicorn
- PostgreSQL 15+, SQLAlchemy 2.0 (async), asyncpg, Alembic
- Pydantic v2 + pydantic-settings
- passlib[bcrypt] + python-jose (JWT в httpOnly cookie)
- openpyxl (Excel), qrcode (QR), Pillow (валидация картинок)
- APScheduler (cron очистки) + HTTP-эндпоинт `/api/cron/cleanup`
- Jinja2 + HTMX + Alpine.js, мобильная вёрстка, PWA (manifest + service worker)
- Яндекс.Метрика (счётчик из env, цели `reachGoal`)

## Быстрый старт через Docker Compose

1. Подготовьте окружение:

   ```bash
   cp .env.example .env
   ```

   Обязательно замените в `.env`:

   - `POSTGRES_PASSWORD` и соответствующий пароль в `DATABASE_URL`;
   - `JWT_SECRET`, `CRON_SECRET` (минимум 32 символа, должны различаться);
   - `ADMIN_LOGIN` / `ADMIN_PASSWORD`, `TEACHER_LOGIN` / `TEACHER_PASSWORD`
     (логины и пароли должны различаться);
   - `APP_BASE_URL` — публичный адрес сайта (используется в QR-кодах);
   - `COOKIE_SECURE=true`, если сайт работает по HTTPS;
   - `YANDEX_METRIKA_ID` — числовой ID счётчика (можно оставить пустым).

   Сгенерировать секреты:

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

2. Запустите:

   ```bash
   docker compose up --build -d
   ```

   Контейнер приложения при старте выполняет `alembic upgrade head`
   (создаёт таблицы и сиды станций) и запускает Uvicorn на одном worker.
   Один worker обязателен: APScheduler не должен дублироваться в процессах.

3. Проверьте: `http://localhost:8000/health` → `{"status":"ok"}`.
   Приложение: `http://localhost:8000/`.

Остановить: `docker compose down`. Данные PostgreSQL и загруженное расписание
хранятся в volume `postgres_data` и `schedule_data`.

### Запуск на Windows без Docker (скрипты)

Если Docker не установлен, но есть PostgreSQL 15+ и Python 3.11+:

```powershell
cd "D:\Игра для шараги"
powershell -ExecutionPolicy Bypass -File .\setup_local.ps1
```

Скрипт создаст `.venv`, установит зависимости, спросит пароль пользователя
`postgres` (PostgreSQL установлен как служба `postgresql-x64-17`), создаст роль
и базу из `.env`, затем применит Alembic-миграции. После этого:

```powershell
powershell -ExecutionPolicy Bypass -File .\start_local.ps1
```

Приложение будет доступно на `http://localhost:8000`. Для доступа с телефона по
Wi-Fi запустите `.\start_local.ps1 -ListenHost 0.0.0.0` и укажите в `.env`
`APP_BASE_URL=http://<IP-компьютера>:8000` (иначе QR-коды станций будут вести
на localhost).

Администратор и преподаватель задаются в `.env` (`ADMIN_LOGIN`/`ADMIN_PASSWORD`,
`TEACHER_LOGIN`/`TEACHER_PASSWORD`). Для локальной конфигурации в `.env` уже
подставлены сгенерированные `JWT_SECRET`, `CRON_SECRET` и пароль БД. Пароль
администратора — в `.env`; при необходимости замените его до первого запуска.

### Запуск без Docker вручную (Linux/macOS или Windows)

Нужен установленный PostgreSQL 15+ и Python 3.11+:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# в .env замените host "db" на "127.0.0.1" в DATABASE_URL
# и укажите POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_DB
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Если роль и база ещё не созданы, их можно создать скриптом
`scripts/init_db.sql` под суперпользователем `postgres`:

```powershell
psql -U postgres -h 127.0.0.1 -d postgres `
  -v db_user=college_open_day -v db_pass=<пароль из .env> -v db_name=college_open_day `
  -f scripts/init_db.sql
```

## Как создать сессию мероприятия

1. Войдите в админку: `/admin/login` (логин и пароль администратора из `.env`).
2. Откройте `/admin/sessions` → «Новая сессия».
3. Укажите дату, время начала и окончания. Код из 6 символов можно оставить
   пустым — сервер сгенерирует его автоматически, либо задайте свой
   (алфавит `ABCDEFGHJKLMNPQRSTUVWXYZ23456789`, без `I`, `O`, `0`, `1`).
4. Сохраните. Код сессии показывается в таблице и на дашборде.

Участник вводит `session_code` на главной в модалке «Начать маршрут» или
открывает `/s/{station_code}`, если в localStorage ещё нет `participant_id`
(тогда страница попросит код сессии, кроме случая, когда активная сессия ровно
одна — её код подставится автоматически).

Сессии создаются **только** через админку; публичной регистрации нет.
Участник создаётся лениво — только после нажатия «Начать маршрут»
(`POST /api/participant/init`).

## Роли: администратор и преподаватель

| Возможность | teacher | admin |
|---|---|---|
| Вход по логину/паролю, JWT в httpOnly cookie | да | да |
| Коды своих станций (QR, TTL 30 минут, отзыв) | да, только `TEACHER_STATION_IDS` | да, любые QR-станции |
| Дашборд, Excel, сессии, программы | нет | да |
| Загрузка/удаление расписания | нет | да |
| Очистка сессии, сброс прогресса, удаление архива | нет | да |

Учётные записи задаются заранее в `.env`; публичной регистрации нет.
Пароли можно указать открытым текстом (удобно при первичной выдаче) — при
старте процесса они хешируются bcrypt; для продакшена лучше положить готовый
bcrypt-хеш в `ADMIN_PASSWORD` / `TEACHER_PASSWORD`.

Как выдать доступ преподавателю:

1. Задайте в `.env` `TEACHER_LOGIN` и `TEACHER_PASSWORD` (либо bcrypt-хеш
   пароля), при необходимости ограничьте станции через `TEACHER_STATION_IDS`.
2. Перезапустите приложение.
3. Передайте преподавателю логин/пароль и адрес `/admin/login`.
4. Преподаватель открывает `/admin/station-codes`, выбирает свою станцию и
   генерирует QR. Код действует 30 минут, на карточке отображается таймер;
   кнопка «Отозвать» делает код недействительным (`403 code_revoked`).
   Преподаватель видит только активные коды своих станций и не имеет доступа
   к дашборду и экспорту.

## Скачивание QR станции

- В `/admin/station-codes` у каждой карточки есть кнопка «Скачать QR».
- Прямой файл: `GET /api/admin/station-codes/{id}/qr.png` (требует входа).
  QR ведёт на `{APP_BASE_URL}/s/{station_code}`.

## Как выгрузить Excel

- Из дашборда `/admin`: кнопка «Выгрузить Excel».
- Или напрямую: `GET /api/admin/export?session_id={uuid}` (нужна cookie
  администратора). Ответ — `StreamingResponse` с
  `Content-Disposition: attachment; filename="open_day_<дата>_<код>.xlsx"`.

Листы книги:

1. **Участники**: `ticket_code`, `event_date`, `created_at`, `last_seen_at`,
   `stations_passed`, `all_done` (`да`/`нет`), `archived_at`.
2. **По станциям**: `station_id`, `station_name`, `redeemed_count`.
3. **Прошли всё**: `ticket_code`, `visited_1` … `visited_5` (время визита).
4. **Сводка**: `event_date`, `registered`, `started`, `all_done`,
   `conversion_%`.

Импорт (опционально) — `/admin/participants` → «Импорт Excel» или
`POST /api/admin/participants/import?session_id={uuid}` (multipart, поле
`file`). Читается **только первый столбец** `ticket_code`; остальные колонки
игнорируются, дубликаты пропускаются (`ON CONFLICT DO NOTHING`), некорректные
коды считаются в `invalid`.

## Как загрузить расписание

1. `/admin/schedule` → выберите PNG, JPG или WEBP до 10 МБ → «Загрузить и
   сделать активной».
2. Новая картинка становится активной, старая автоматически получает
   `is_active=false` (частичный уникальный индекс не даёт иметь две активные).
3. Активную картинку удалить нельзя (`DELETE /api/admin/schedule/{id}` → `409`);
   сначала загрузите новую.
4. Публичная страница `/schedule` показывает активную картинку с `?v=timestamp`
   (сброс кэша), `loading="lazy"`, кнопками «Скачать»
   (`GET /api/schedule/download`) и «Открыть в полном размере».
5. Старые неактивные картинки старше 90 дней удаляются cron-очисткой вместе с
   файлами с диска.

Путь хранения в Docker — `/data/schedule` (volume `schedule_data`), локально —
`SCHEDULE_UPLOAD_DIR` из `.env` (по умолчанию `storage/schedule`).

## Очистка (cron)

Каждый час (минута `CLEANUP_CRON_MINUTE`, часовой пояс `TIMEZONE`) APScheduler
запускает очистку. Дополнительно доступен ручной запуск:

```bash
curl -X POST http://localhost:8000/api/cron/cleanup \
  -H "Authorization: Bearer <CRON_SECRET>"
```

Правила:

1. Архивировать участников завершившихся сессий (`ends_at < now()-1h`,
   визитов < 5, `archived_at IS NULL`).
2. Удалить архивированных старше 14 дней (каскадом визиты/события).
3. Удалить `station_codes` с `expires_at < now()-1d`.
4. Удалить `event_sessions` с `ends_at < now()-90d`, **кроме** сессий, где есть
   участник с 5/5 (иначе каскад уничтожил бы метрику).
5. Страховка: архивировать `last_seen_at < now()-7d` и визитов < 5.
6. Удалить неактивные `schedule_images` старше 90 дней и их файлы.

Участники с 5 визитами не архивируются и не удаляются никогда. Удаление
сессии вручную/в cron также защищено: сессия с 5/5 не удаляется (`409`).

## API (кратко)

Публичные:

- `POST /api/participant/init {session_code}` → `{participant_id, ticket_code, visited[], total:5, all_done}`
- `POST /api/participant/restore {ticket_code}` → то же; rate-limit 10/мин/IP (`429`)
- `GET /api/participant/me` (`X-Participant-Id`) → то же
- `POST /api/code/redeem {station_code}` (`X-Participant-Id`) → `200` | `409 already_visited` | `410 code_expired` | `403 code_revoked`
- `POST /api/event {kind: "vk_click" | "max_click"}` (`X-Participant-Id`) — визит станции 4/5
- `GET /api/schedule/download`, `GET /schedule/image/{id}`
- `GET /api/participant/ticket-qr.png?ticket_code=...` — PNG QR участника

Админка (cookie JWT):

- `POST /api/admin/login`, `POST /api/admin/logout`, `GET /api/admin/me`
- `GET /api/admin/dashboard?session_id=`
- `GET /api/admin/export?session_id=`
- `POST/GET /api/admin/sessions`, `PATCH/DELETE /api/admin/sessions/{id}`,
  `POST /api/admin/sessions/{id}/cleanup`
- `GET/POST /api/admin/station-codes`, `POST /api/admin/station-codes/{id}/revoke`,
  `GET /api/admin/station-codes/{id}/qr.png`
- `GET/POST /api/admin/programs`, `PATCH/DELETE /api/admin/programs/{id}`
- `GET /api/admin/participants`, `POST /api/admin/participants/{id}/reset`,
  `DELETE /api/admin/participants/{id}`, `POST /api/admin/participants/import`
- `GET /api/admin/schedule`, `POST /api/admin/schedule/upload`,
  `DELETE /api/admin/schedule/{id}`, `GET /api/admin/schedule/{id}/file`

Служебные:

- `POST /api/cron/cleanup` (`Authorization: Bearer CRON_SECRET`)

Каждый запрос участника (`init`, `restore`, `me`, `redeem`, `event`) обновляет
`last_seen_at`. Погашение кода выполняется в транзакции с
`SELECT ... FOR UPDATE` на `station_codes`, визит вставляется через
`ON CONFLICT DO NOTHING`.

## Страницы

- `/` — полноэкранная анимация «Добро пожаловать в Колледж Президентской
  академии!», «Начать маршрут», «У меня уже есть код».
- `/route` — прогресс 5 станций, «Мой код» (ticket_code + QR + «Сохранить PNG»),
  «Сканировать QR» (html5-qrcode), ссылки ВК/MAX с UTM, отзыв на Яндекс.Картах
  с UTM. При 5/5 — маскот и «Покажи код на стойке».
- `/s/{station_code}` — страница погашения QR станции: проверяет TTL/отзыв,
  берёт `participant_id` из localStorage, при отсутствии создаёт участника
  (если известна активная сессия) и переводит на `/route` с тостом
  «Станция засчитана ✅».
- `/block1` — три направления, программы в `<details>` (таблица `programs`,
  редактируется в `/admin/programs`).
- `/schedule` — активная картинка расписания.
- `/admin/*` — админка (`/admin`, `/admin/sessions`, `/admin/participants`,
  `/admin/programs`, `/admin/station-codes`, `/admin/schedule`).

## Брендинг

- Переменные и шрифты: `app/static/css/brand.css`
  (`--brand-primary: #004C79`, `--brand-secondary: #002B5B`,
  `--brand-accent: #C81240`, `--brand-bg: #F7F4EF`, `--brand-text: #13233F`,
  `--brand-gradient`, `--font-main`, `--font-mono`).
- Ассеты: `app/static/brand/` — логотип (`logo.png`, `logo-mark.png`), маскот
  (`mascot.png`), паттерн (`pattern.png`), favicon.
- Шрифты: `app/static/fonts/` — Noto Sans (основной), Oswald (заголовки),
  Montserrat (акценты) из брендбука.
- Иконки PWA: `app/static/icons/`.

## PWA

- `manifest.json` (standalone, `theme_color #002B5B`) и `sw.js` (кэш статики и
  страниц-оболочек; API и `/s/*` не кэшируются).
- «Добавить на главный экран» доступно в мобильных браузерах. Для HTTPS
  включите `COOKIE_SECURE=true`.
- HTMX лежит локально (`app/static/js/vendor/htmx.min.js`). Alpine.js и
  html5-qrcode подключаются с CDN; интерфейс работает и без Alpine (основная
  логика — на vanilla JS), а при недоступности html5-qrcode на `/route`
  остаётся ручной ввод кода станции из QR. Для полностью офлайн-сканирования
  положите `html5-qrcode.min.js` в `app/static/js/vendor/` и замените
  ссылку в `app/templates/route.html` на локальную.

## Яндекс.Метрика и UTM

- Счётчик подключается в `<head>` из `YANDEX_METRIKA_ID`.
- Цели `ym reachGoal`: `station_1` … `station_5`, `vk_subscribe`,
  `max_subscribe`, `review_click`, `all_stations_done`.
- Внешние ссылки размечены UTM:
  `utm_source=event&utm_medium=qr&utm_campaign=open_day&utm_content=station4|station5|review`.

## Тесты

```bash
pip install -r requirements-dev.txt
pytest
```

Тесты используют SQLite (aiosqlite) и не требуют PostgreSQL. Покрыты:
генерация кодов, истёкший код, повторный скан, отзыв кода, restore и
rate-limit, клики ВК/MAX, архивация и защита 5/5, очистка кодов и файлов
расписания, дашборд, Excel-экспорт, загрузка/скачивание/удаление расписания,
роли teacher/admin, CRUD сессий и программ, импорт только кодов, отсутствие
ПД-колонок, cron-эндпоинт, рендер публичных страниц.

## Заметки по безопасности

- Пароли и секреты — только в `.env` (не коммитить; `.env` в `.gitignore`).
- JWT в httpOnly cookie, `SameSite=Lax`; для HTTPS — `COOKIE_SECURE=true`.
- Публичной регистрации администраторов/преподавателей нет.
- Публичный доступ к загруженному расписанию — только активная картинка.
- Неактивные картинки и файлы удаляются после успешного коммита; имена файлов
  генерируются сервером (UUID), исходное имя сохраняется только в БД.
- Импорт Excel читает только `ticket_code`; ФИО/телефоны/почта игнорируются.
- Персональные данные не собираются и не хранятся: нет полей имени, телефона,
  почты, `device_hash`.

## Структура

```text
app/
  main.py            # FastAPI app, роутеры, lifespan (scheduler)
  config.py          # настройки из env
  db.py              # async engine/session
  models.py          # SQLAlchemy 2.0 модели
  auth.py            # bcrypt + JWT в cookie, роли
  schemas.py         # Pydantic v2
  errors.py          # ApiError + JSON-обработчик
  dependencies.py    # X-Participant-Id
  templating.py      # Jinja2 + фильтр money
  timeutils.py       # локальное время/UTC
  scheduler.py       # APScheduler (очистка раз в час)
  services/
    codes.py         # генерация кодов, redeem, клики, station_codes
    participants.py  # init/restore/me
    cleanup.py       # 6 правил очистки
    dashboard.py     # FILTER + CTE
    export.py        # openpyxl write_only
    schedule.py      # загрузка/удаление расписания
    admin_ops.py     # сессии, программы, участники, импорт, отзыв
    rate_limit.py    # sliding window (restore/login)
  routers/
    participant.py   # /api/participant/*, /api/event
    station.py       # /api/code/redeem, /s/{code}
    auth_api.py      # /api/admin/login|logout|me
    admin_api.py     # /api/admin/*
    cron.py          # /api/cron/cleanup
    pages.py         # публичные и админ-страницы, PWA-эндпоинты
  templates/         # base + публичные + admin/*
  static/            # css, js (vendor), brand, icons, fonts, manifest.json
alembic/             # env.py + миграция 0001 (схема + сиды станций)
tests/               # pytest (SQLite/aiosqlite)
Dockerfile, docker-compose.yml, requirements*.txt, .env.example
```
