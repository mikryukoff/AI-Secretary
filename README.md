# AI-Secretary

AI-Secretary — локальный помощник для одного владельца. Он хранит задачи, идеи, заметки и планы и поддерживает фильтры и буквальный поиск. Предметные записи доступны через HTTP, команды Telegram и локальный MCP. Напоминания, брифинг и смысловой поиск запланированы в следующих итерациях.

## Состояние проекта

Инфраструктурный контур SEC-003 запускает FastAPI на Windows и PostgreSQL в Compose-проекте `ai-secretary`. SEC-004–SEC-007 добавили доменные модели, схему БД, асинхронные репозитории и прикладные сценарии. SEC-008 открывает владельцу создание и чтение записей по HTTP. [Перечень переноса из Common](docs/iterations/01-common-transfer.md)

Foundation завершена. Итоговый прогон, восстановление БД и результаты эксперимента с локальной LLM зафиксированы в [плане итерации](docs/iterations/01-foundation.md#итоговое-ревью-sec-012).

Вторая итерация завершена. Telegram на aiogram, локальные MCP-сервер и клиент прошли сквозные проверки. Владелец проверил команды в личном чате отдельного тестового бота. [Результаты приёмки](docs/iterations/02-telegram-mcp.md#результат-sec-021)

## Запуск на Windows

Нужны Python 3.13, uv и запущенный Docker Desktop в режиме Linux-контейнеров. Команды выполняются из корня репозитория.

```powershell
uv sync --locked --group dev
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Задай `DB_PASSWORD` в локальном `.env` перед первым запуском Compose. Одинарные кавычки сохраняют буквальные `$` и `#`. БД опубликована на `127.0.0.1:15432`. Если порт занят или зарезервирован Windows, измени `DB_PORT` в `.env`. Приложение, Alembic и Compose читают эти же настройки. Для проверки Compose используй `config --quiet`, чтобы разрешённые значения не выводились в терминал.

```powershell
docker compose config --quiet
docker compose up -d --wait db
uv run alembic -c backend/alembic.ini upgrade head
uv run alembic -c backend/alembic.ini current
uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Выбран официальный образ `pgvector/pgvector:0.8.7-pg17-bookworm`. Тег закрепляет версию расширения, основную версию PostgreSQL и вариант Debian. Данные сохраняются в `ai-secretary_postgres_data`. Роль `DB_USER`, созданная при первой инициализации локального контейнера, может установить расширение. Она используется для миграций и подключения приложения в локальном контуре. Изменение `DB_PASSWORD` после инициализации тома само по себе пароль роли не меняет. [Теги образов pgvector](https://github.com/pgvector/pgvector#docker)

В другом терминале проверь HTTP и наличие расширения:

```powershell
curl.exe --noproxy "*" -i http://127.0.0.1:8000/health
curl.exe --noproxy "*" -i http://127.0.0.1:8000/ready
docker compose exec -T db psql -U secretary -d secretary -c "SELECT extversion FROM pg_extension WHERE extname = 'vector';"
```

`/health` проверяет процесс. `/ready` использует прикладное asyncpg-соединение и проверяет наличие `vector` с общим таймаутом 2 секунды, включая получение соединения. Оба возвращают `200` при готовой БД. При остановленной БД или отсутствующем расширении `/ready` возвращает `503` с кодом `service_not_ready`. FastAPI может стартовать с настроенным DSN при выключенной БД. Миграции запускаются командой Alembic. События HTTP логируются Loguru с `X-Request-ID`.

## Предметная схема

На пустой БД команда `upgrade head` сначала устанавливает `vector` ревизией `0001_enable_vector`, затем создаёт таблицы `users`, `tasks`, `ideas`, `notes` и `plans` ревизией `0002_domain`. Модели и метаданные Alembic находятся в `backend/app/infrastructure/db/models.py`. Первичные и внешние ключи предметных сущностей используют UUID.

Составной внешний ключ `tasks(plan_id, user_id)` разрешает задаче ссылаться на план её владельца. PostgreSQL проверяет взаимоисключение дедлайнов и согласованность статуса с временем завершения. ORM при `flush` проверяет предыдущую версию записи и повышает её при успешном изменении. [Подробности схемы](docs/architecture.md#предметная-модель)

## Репозитории

В `backend/app/infrastructure/repositories/` профиль владельца создаётся и читается по UUID через `UserRepository`. Репозитории задач, идей, заметок и планов возвращают доменные модели. Их `get` и `list_for_owner` фильтруют по UUID владельца в SQL. Списки отсортированы от новых записей к старым, при равном времени используется UUID. Можно задать лимит, а для задач — фильтр по статусу.

`add` вставляет новую запись и выполняет `flush` в переданной `AsyncSession`. Новые задачи, идеи, заметки и планы начинаются с версии 1. Вызывающий код управляет `commit` и `rollback` для всех репозиториев, участвующих в операции.

## Прикладные сценарии

В `backend/app/application/` сервисы `TaskService`, `IdeaService`, `NoteService` и `PlanService` предоставляют `create`, `get` и `list`. Они получают фабрику сессий и `Clock`. Например, при создании задачи `TaskService` назначает UUID и время, проверяет дедлайн и передаёт валидную модель в транзакцию. В ней проверяются владелец и доступность связанного плана, затем репозиторий вставляет задачу через `flush`. Успех возвращается после `commit`, при ошибке транзакция откатывается.

`OwnerService.get_or_create` получает или создаёт профиль по доверенному UUID и сохраняет существующие настройки при повторных вызовах. `TaskService.search` ищет подстроку в заголовке или описании задач владельца без учёта регистра. `%` и `_` обрабатываются как буквальные символы. Доступны фильтр статуса и лимит.

## Предметный HTTP API

В локальном `.env` или окружении задай `OWNER_ID` и `OWNER_API_TOKEN`. Для новой БД сгенерируй UUID один раз с помощью `uuid.uuid4()`. Если профиль уже создан, используй его UUID. Сгенерируй секрет через `secrets.token_urlsafe(32)` и храни его локально. Для ротации токена замени секрет и перезапусти приложение с тем же `OWNER_ID`. При первом авторизованном запросе создаётся профиль с `OWNER_TIMEZONE`, по умолчанию `Asia/Yekaterinburg`. [ADR-011](docs/adr/011-foundation-http-auth.md)

Передавай токен в `Authorization: Bearer <token>`. При локальном запуске его можно ввести кнопкой **Authorize** в Swagger UI на `/docs`. Без обеих настроек предметные маршруты возвращают `503`, а `/health` и `/ready` продолжают выполнять свои проверки.

| Маршрут | Доступные операции |
| --- | --- |
| `/tasks` | POST создаёт задачу. GET возвращает список с `limit` и `status`, а с `query` выполняет поиск буквальной подстроки. |
| `/tasks/{task_id}` | GET читает задачу по UUID. |
| `/ideas`, `/notes`, `/plans` | POST создаёт запись. GET возвращает список с необязательным `limit`. |

В каждом POST передай UUID исходной операции в поле `creation_operation_id`. Успешное создание возвращает `201`. Для задач можно задать один дедлайн, `due_date` в формате `YYYY-MM-DD` или `due_at` с часовым поясом. Ответы об ошибках используют `ErrorResponse` с `request_id`, совпадающим с заголовком `X-Request-ID`.

## Telegram long polling

Telegram-бот и его дальнейшие расширения используют aiogram.

В локальном `.env` укажи `TELEGRAM_BOT_TOKEN`, числовой `TELEGRAM_OWNER_USER_ID` и общий с HTTP `OWNER_ID`. После установки зависимостей, запуска PostgreSQL и применения миграций запусти из корня репозитория один процесс бота.

```powershell
uv run --locked python -m backend.app.adapters.telegram
```

В личном чате владельца `/help` покажет доступные команды. `/task`, `/idea`, `/note` и `/plan` создают записи. `/tasks`, `/ideas`, `/notes`, `/plans`, `/today`, `/search` и `/get_task` читают и ищут их. Для отключения отдельных предметных команд задай `TELEGRAM_DISABLED_COMMANDS` списком имён без слэша через запятую и перезапусти бот.

Для остановки используй Ctrl+C. При активном webhook или конфликте с другим процессом бот завершится с технической ошибкой. [Команды и правила обработки](docs/iterations/02-telegram-mcp.md#telegram-команды)

## Локальный MCP stdio

Примени миграции и настрой общий `OWNER_ID` и доступ к PostgreSQL. Проектный клиент запускает сервер как дочерний процесс и закрывает его при выходе.

```powershell
uv run --locked python -m backend.app.infrastructure.mcp list
uv run --locked python -m backend.app.infrastructure.mcp call list_tasks '{}'
```

Для Create передай `--operation-id <UUID>` и сохрани тот же UUID при повторе той же операции. Успешный вызов печатает JSON в stdout, ошибки записываются техническими событиями в stderr.

Другой доверенный локальный клиент может запустить сервер из корня репозитория по этой команде.

```powershell
uv run --locked python -m backend.app.adapters.mcp
```

`tools/list` возвращает схемы доступных Create/Read. Чтобы отключить отдельные инструменты, укажи их имена через запятую в `MCP_DISABLED_TOOLS` и перезапусти процесс. При Create клиент передаёт UUID в `params._meta["ai-secretary/operation-id"]` и сохраняет его при повторе той же операции. Владелец задаётся конфигурацией процесса. JSON-RPC идёт через stdout, технические события через stderr. [Контракт MCP](docs/iterations/02-telegram-mcp.md#mcp-инструменты)

## Проверки

```powershell
uv run ruff check .
uv run pytest -q
```

По умолчанию проверки с реальной БД пропускаются. Для них нужна явно указанная отдельная PostgreSQL с именем, оканчивающимся на `_test`. Например, один раз создай `secretary_local_test` в локальном контейнере, примени к ней цепочку миграций и передай её URL через `SECRETARY_TEST_DATABASE_URL`. Ниже команды для стандартной роли `secretary`.

```powershell
docker compose exec -T db createdb -U secretary secretary_local_test
$previousName = $env:DB_NAME
$previousTestUrl = $env:SECRETARY_TEST_DATABASE_URL
try {
    $env:DB_NAME = 'secretary_local_test'
    uv run alembic -c backend/alembic.ini upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'Test database migration failed' }
    $env:SECRETARY_TEST_DATABASE_URL = uv run python -c "from backend.app.config.config import load_database_settings; from backend.app.infrastructure.db.database import build_database_url; print(build_database_url(load_database_settings()).render_as_string(hide_password=False))"
    if ($LASTEXITCODE -ne 0) { throw 'Test database URL configuration failed' }
    uv run pytest -q -m integration
} finally {
    $env:DB_NAME = $previousName
    $env:SECRETARY_TEST_DATABASE_URL = $previousTestUrl
}
```

Проверка восстановления при запущенном backend использует `docker compose stop db` и затем `docker compose up -d --wait db`. Статусы `/health` и `/ready` при этом проходят последовательность `200/200 → 200/503 → 200/200`.

Создание архива и проверка восстановления в отдельную БД описаны в [инструкции SEC-010](docs/iterations/01-backup-restore.md).

## Документация

- [Архитектура](docs/architecture.md) и [решения ADR](docs/adr/README.md)
- [План Foundation](docs/iterations/01-foundation.md), [Telegram + MCP](docs/iterations/02-telegram-mcp.md) и [чек-лист готовности](CHECK_LIST.md)
- [Roadmap](docs/roadmap.md)
- Локальные инструкции агента хранятся в `AGENTS.md`.
