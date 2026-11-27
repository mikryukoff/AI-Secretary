# ADR-002 — PostgreSQL + pgvector

Статус: Принято.

## Решение
Одна БД для предметных данных, FTS и векторов; asyncpg, Alembic.

## Альтернативы и последствия
MySQL + Qdrant/Chroma: два хранилища и синхронизация.
