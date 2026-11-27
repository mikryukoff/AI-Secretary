# Перенос из Common для Foundation

Источник — репозиторий `D:\Programming\Python\Common`, коммит `5c0aa9c5a91691e73e330673d83aa88a0d81125a` (`feat: update template for other AI-agents`). В SEC-001 аудит проводился на `c785e30` с локальными правками. Новый коммит содержит изменения в файлах, отмеченных в SEC-001 как локально изменённые. В начале SEC-002 рабочее дерево Common было чистым. Для переноса использовать содержимое закреплённого коммита. Изменения за его пределами рассматривать отдельно.

Перечень фиксирует будущий перенос. SEC-002 ограничен документацией, правилами и Git ignore.

## Переносится без изменений

| Путь в Common | Назначение |
| --- | --- |
| `.python-version` | В AI-Secretary уже есть то же значение `3.13`. |
| `backend/alembic/script.py.mako` | Шаблон ревизии Alembic. |
| `backend/app/api/routers/health.py`, `backend/app/api/schemas/health.py` | Liveness-контракт. Readiness добавляется отдельно. |
| `backend/app/api/schemas/error_response.py`, `backend/app/shared/exceptions.py` | Общий контракт ошибок. |
| `backend/app/shared/log_redaction.py`, `backend/app/shared/request_log_context.py`, `backend/app/shared/text.py` | Маскирование, контекст запроса и текстовые утилиты. Переносить вместе с использующим их кодом или тестом. |

## Переносится с адаптацией

| Путь в Common | Что адаптировать |
| --- | --- |
| `pyproject.toml`, `uv.lock` | Перенести нужную конфигурацию pytest/Ruff и метаданные пакета. Выбрать зависимости для используемого кода, заменить драйвер на asyncpg и пересоздать lockfile Secretary. |
| `.env.example`, `docker-compose.yml`, `Dockerfile`, `.dockerignore`, `backend/entrypoint.sh` | В SEC-003 взять конфигурацию как образец. Настроить PostgreSQL + pgvector, новое имя проекта и том, адреса Windows и Compose. Для стандартной локальной разработки достаточно сервиса `db` и backend на Windows. Dockerfile и entrypoint backend нужны только для контейнерного режима. Миграции Secretary запускаются явно. |
| `backend/app/main.py`, `backend/app/api/dependencies.py`, `backend/app/api/exception_handlers.py` | Оставить сборку приложения, обработку ошибок и инфраструктурные проверки. Убрать привязку к Common bootstrap, UI, admin и cookie-auth. Не добавлять предметных роутеров до SEC-008. |
| `backend/app/config/{__init__,config}.py`, `backend/app/infrastructure/db/database.py` | Перенести загрузку настроек, сборку URL и async engine. Убрать автоматический commit DI-сессии, наследуемые целочисленные ID и наивные даты. Сохранить безопасные правила для production при добавлении используемых настроек. |
| `backend/alembic.ini`, `backend/alembic/{README,env.py}` | Оставить async-схему запуска, использовать DSN Secretary и новую историю ревизий. SEC-003 готовит расширение `vector`, SEC-005 добавляет предметную схему. |
| `backend/app/infrastructure/repositories/{user_repository,audit_repository}.py`, `backend/app/application/exceptions.py` | Использовать как образцы запросов и типизированных ошибок по мере появления use cases. Владелец имеет UUID, запросы проверяют owner scope, транзакцией управляет application. Аудит auth Common отдельно не переносится. |
| `backend/app/shared/logging_config.py` | Сохранить Loguru, структурированные события и редактирование чувствительных данных. Удалить зависимость от cookie/JWT Common, сохранить корреляцию запросов. |
| `backend/tests/{conftest,test_config_security_hardening,test_exception_handlers,test_exception_models,test_log_redaction,test_logging_serialize,test_shared_utils}.py` | Перенести проверки сохранившихся контрактов, исключить зависимость от Common auth. Интеграционные проверки используют отдельную PostgreSQL, явно указанную в тестовом окружении. |
| `backend/**/__init__.py` | Добавлять маркеры пакетов и экспорты только для фактически переносимых модулей, сверяя импорты. |

## Не переносится

| Путь в Common | Причина |
| --- | --- |
| `backend/alembic/versions/001_create_users_and_audit.py`, `backend/app/infrastructure/db/models/{user,audit_log}.py`, `backend/app/domain/models/user.py` | Схема Common обслуживает многопользовательский auth с числовыми ID. Secretary определяет свою доменную и ORM-модели в SEC-004/005. |
| `backend/app/api/{routers,schemas}/{auth,admin}.py`, `backend/app/application/{auth_service,admin_users_service}.py`, `backend/app/application/security/`, `backend/app/security/`, `backend/app/shared/user_log_key.py` | Многопользовательский auth, роли, bootstrap, временные пароли и файловое шифрование Common. Механизм входа для владельца Secretary определяется до SEC-008. |
| `backend/tests/{test_login_rate_limit,test_security_core}.py`, `backend/app/shared/path_safety.py`, `backend/app/infrastructure/files/`, `backend/app/application/jobs/`, `backend/scripts/`, `data/.gitkeep` | Привязанные к Common проверки, неиспользуемые утилиты и заготовки. Тесты общих утилит при переносе очищаются от проверок неиспользуемых функций. |
| `frontend/`, `deploy/` | Веб-UI и публичный reverse proxy вне Foundation. |
| `AGENTS.md`, `README.md`, `CLAUDE.md`, `Шпаргалка.md`, `.gitignore`, `.codex/rules/`, `.cursor/rules/`, `.claude/rules/` | Документация и правила адаптированы в AI-Secretary. |
| `.codex/config.toml`, `.vscode/settings.json`, `.agents/skills/` из Common, реальные `.env`, виртуальные окружения, кэши, логи, БД и пользовательские данные | Локальные настройки и данные исключены из переноса. В AI-Secretary уже есть общий навык Sema. |

## Точки проверки на следующих этапах

- SEC-003 проверяет установленный `vector` в отдельной БД Secretary, работающий DSN для приложения и Alembic и поведение `/health` и `/ready` при потере и восстановлении соединения. Нужно выбрать тег образа, проверить порт, права миграционной роли и пароль со спецсимволами.
- SEC-005 проверяет новую схему на пустой PostgreSQL, включая UUID, целостность связей по владельцу и UTC. SEC-006/007 проверяют commit в application и rollback при сбое.
- До SEC-008 нужно определить доверенный источник идентичности владельца и границы доступа локального HTTP. Привязка к loopback ограничивает сетевую доступность, а доступ к предметным операциям требует отдельной проверки.
