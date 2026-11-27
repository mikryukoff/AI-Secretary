---
paths:
  - "backend/alembic/**"
  - "backend/alembic.ini"
  - "backend/app/infrastructure/**"
  - "backend/app/config/**"
  - "backend/app/application/**"
---

# PostgreSQL, миграции и репозитории

- Хранилище — PostgreSQL + pgvector, SQLAlchemy Async и `asyncpg`. Приложение и Alembic используют единый источник настроек `postgresql+asyncpg`. Собирай URL с учётом экранирования, исключай секреты из логов.
- Изменения схемы проводи ревизиями в `backend/alembic/versions/`. Для SEC-003 нужна цепочка Secretary с расширением `vector`, предметная схема добавляется в SEC-005. Ревизии и данные Common остаются в исходном проекте. Миграции применяй явно к выделенной БД Secretary.
- После настройки Alembic используй `uv run alembic -c backend/alembic.ini heads`, `upgrade head` и `current`. Для предметных изменений можно сгенерировать ревизию через `revision --autogenerate`, затем проверить DDL и прогнать цепочку на пустой тестовой БД.
- Первичные и внешние ключи предметных сущностей используют UUID. Схема защищает целостность ссылок по владельцу. Для абсолютных дат сохраняй временную зону, для календарных дат используй `DATE`.
- Репозитории в `infrastructure/repositories/` выполняют запросы и при необходимости `flush`. `commit` и `rollback` принадлежат application. Фабрика и DI управляют жизненным циклом сессии без автоматического commit после запроса. Контроль связанной записи и запись данных входят в одну прикладную транзакцию.
- SQL и `session.execute` остаются в infrastructure или ревизиях. API получает сервисы, а application работает с хранилищем через репозитории.
