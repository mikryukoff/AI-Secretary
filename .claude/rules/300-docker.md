---
paths:
  - "Dockerfile"
  - "**/Dockerfile"
  - ".dockerignore"
  - "**/.dockerignore"
  - "compose.yml"
  - "compose.yaml"
  - "docker-compose.yml"
  - "docker-compose.yaml"
  - ".env.example"
  - "backend/entrypoint.sh"
---

# Docker и локальная разработка

- Основной режим разработки — Python 3.13 на Windows и PostgreSQL в Docker. Сервис БД — `db` с закреплённым образом PostgreSQL + pgvector, отдельным именованным томом и уникальным именем Compose-проекта.
- Публикуй порты БД, backend и опционального Adminer только на loopback. На Windows используй `127.0.0.1` и опубликованный порт БД. В сети Compose используй имя сервиса `db`. Adminer, если включён, помещай в профиль `tools`.
- Передавай настройки и секреты через окружение и локальный `.env`. В `.env.example` используй только демонстрационные значения.
- Проверяй готовность сервиса БД через `pg_isready` и состояние backend через `/health`. Для контейнерного backend при необходимости используй `depends_on: condition: service_healthy`. Прикладное подключение к БД проверяет `/ready`. Запускай Alembic явно для БД Secretary.
- Для контейнерного режима backend используй multi-stage Dockerfile на `python:3.13-slim`, закреплённую версию uv и `uv sync --locked`. Установи `PYTHONPATH=/app`, запускай процесс непривилегированным пользователем. Uvicorn может слушать `0.0.0.0:8000` внутри контейнера при публикации только на loopback хоста.
- Исключай из build context `.env` и секреты, локальные данные и логи, `.git/`, виртуальное окружение, `__pycache__/` и кэши тестов и линтера.
