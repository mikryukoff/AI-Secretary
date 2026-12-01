# AGENTS.md

**AI-Secretary** — локальный однопользовательский помощник с памятью для задач, идей, заметок и планов. Текущий этап — [Foundation](docs/iterations/01-foundation.md). Работай только над согласованной задачей. Предметный API этой итерации ограничен Create/Read с [аутентификацией владельца](docs/adr/011-foundation-http-auth.md). Telegram, LangGraph, MCP-сервер приложения, embeddings, RAG и планировщик относятся к следующим итерациям.

## Стек и карта

Стек SEC-003 — Python 3.13, uv, FastAPI + Uvicorn, PostgreSQL + pgvector, SQLAlchemy Async + asyncpg, Alembic, Loguru, pytest и Ruff. Локально Python запускается на Windows, PostgreSQL — в Docker. HTTP и БД доступны через loopback.

| Путь | Назначение |
| --- | --- |
| `pyproject.toml`, `uv.lock`, `.python-version` | Зависимости и инструменты |
| `docker-compose.yml`, `.env.example` | Локальный PostgreSQL и пример настроек |
| `docs/`, `CHECK_LIST.md` | Архитектура, ADR, план и критерии готовности |
| `backend/app/main.py`, `backend/app/api/` | Точка входа, Create/Read, DI, liveness и readiness |
| `backend/app/application/` | Readiness, создание и чтение записей, поиск задач и профиль владельца |
| `backend/app/{config,infrastructure,shared}/` | Настройки, async-доступ к БД, ошибки и логи |
| `backend/app/infrastructure/db/models.py` | ORM-модели и метаданные для Alembic |
| `backend/app/infrastructure/repositories/` | Асинхронное создание и чтение доменных записей |
| `backend/alembic/`, `backend/tests/` | Миграции `vector` и предметной схемы, проверки приложения и БД |
| `backend/app/domain/` | Модели владельца, задач и памяти, доменные инварианты и `Clock` |
| `backend/app/security/` | Bearer-аутентификация владельца |
| `backend/app/adapters/` | Будущие входные Telegram, MCP и worker |

Зависимости направлены `api/adapters → application → domain ← infrastructure`. Application может использовать infrastructure и управляет транзакциями. Репозитории выполняют запросы и `flush`, а границы commit и rollback остаются в application. Domain свободен от I/O и фреймворков. Абсолютные импорты Python начинаются с `backend.app.*`. Подробности — в тематических правилах.

## Команды

Команды выполняются из корня проекта. Перед запуском БД подготовь локальный `.env` по [README](README.md#запуск-на-windows).

| Действие | Команды |
| --- | --- |
| Зависимости | `uv sync --locked --group dev`, после их изменения — `uv lock` |
| БД и миграции | `docker compose up -d --wait db`, `uv run alembic -c backend/alembic.ini upgrade head` для отдельной БД Secretary |
| HTTP | `uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --no-access-log`, `GET /health`, `GET /ready` и [предметный API](README.md#предметный-http-api) |
| Проверки | `uv run ruff check .`, `uv run pytest -q`. Интеграционный тест требует явно указанной отдельной PostgreSQL |

## Документация и правила

Перед работой прочитай [README](README.md), [архитектуру](docs/architecture.md) и план текущей итерации. Для решений и прогресса используй [ADR](docs/adr/README.md), [roadmap](docs/roadmap.md) и [чек-лист](CHECK_LIST.md). Источник и состав будущего переноса описаны в [перечне Common](docs/iterations/01-common-transfer.md).

| Правило Codex | Когда читать |
| --- | --- |
| [000-core](.codex/rules/000-core.md) | Всегда |
| [100-python](.codex/rules/100-python.md) | Python, обязательные докстринги, ошибки и логирование |
| [110-fastapi](.codex/rules/110-fastapi.md) | API, DI и аутентификация |
| [120-domain](.codex/rules/120-domain.md) | Domain и application |
| [200-tests](.codex/rules/200-tests.md) | Тесты |
| [210-migrations](.codex/rules/210-migrations.md) | БД, репозитории и Alembic |
| [300-docker](.codex/rules/300-docker.md) | Docker и локальное окружение |

Общие требования синхронизируй с `.cursor/rules/*.mdc` и `.claude/rules/*.md`. Форматы описаны в [правилах Codex](.codex/rules/README.md).

## Навигация через Sema

Когда Sema MCP доступен, для поиска по смыслу следуй [навыку sema-code-navigation](.agents/skills/sema-code-navigation/SKILL.md). Начинай с `search_code`, открывай найденный символ через `get_code`, перед добавлением помощника используй `check_reuse`, перед изменением известного символа — `impact_analysis`. Для обзора структуры используй `repo_map`. При недоступном MCP или устаревшем индексе используй обычную навигацию и указывай фактический способ проверки. Точные совпадения и проверки отсутствия делай через `rg`.
