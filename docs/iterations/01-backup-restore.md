# SEC-010 — Резервное копирование и восстановление

Команды выполняются из корня проекта на Windows при запущенном сервисе PostgreSQL `db`. Ниже используются стандартные имя БД и роль `secretary`. Если они изменены в локальных настройках, подставь свои значения. Архив содержит предметные данные и хранится вне репозитория.

## Создать архив

`pg_dump` сохраняет согласованный снимок одной БД в формате custom. В PowerShell файл копируется из контейнера через `docker compose cp`. [Документация pg_dump](https://www.postgresql.org/docs/17/app-pgdump.html)

```powershell
$sourceDb = 'secretary'
$dbUser = 'secretary'
$suffix = [guid]::NewGuid().ToString('N').Substring(0, 12)
$backupDir = Join-Path $env:LOCALAPPDATA 'AI-Secretary\backups'
$archive = Join-Path $backupDir "secretary-$suffix.dump"
$remote = "/tmp/secretary-$suffix.dump"
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null

try {
    docker compose exec -T db pg_dump -U $dbUser -Fc --file $remote --dbname $sourceDb
    if ($LASTEXITCODE -ne 0) { throw 'pg_dump failed' }
    docker compose cp "db:$remote" $archive
    if ($LASTEXITCODE -ne 0) { throw 'Backup copy failed' }
    Get-FileHash -Algorithm SHA256 -LiteralPath $archive
} finally {
    docker compose exec -T db rm -f -- $remote
}
```

## Восстановить в отдельную БД

Используй архив из доверенного источника и новое имя БД с суффиксом `_test`. Пустая БД создаётся из `template0`. `pg_restore` выполняет восстановление в одной транзакции и останавливается на ошибке. [Документация pg_restore](https://www.postgresql.org/docs/17/app-pgrestore.html)

```powershell
$restoreId = [guid]::NewGuid().ToString('N').Substring(0, 12)
$restoreDb = "secretary_restore_${restoreId}_test"
$remote = "/tmp/secretary-restore-$restoreId.dump"
docker compose exec -T db createdb -U $dbUser --template=template0 $restoreDb
if ($LASTEXITCODE -ne 0) { throw 'Restore database creation failed' }

try {
    docker compose cp $archive "db:$remote"
    if ($LASTEXITCODE -ne 0) { throw 'Restore archive copy failed' }
    docker compose exec -T db pg_restore -U $dbUser --single-transaction --exit-on-error --no-owner --no-acl --dbname $restoreDb $remote
    if ($LASTEXITCODE -ne 0) { throw 'pg_restore failed' }
} finally {
    docker compose exec -T db rm -f -- $remote
}

$previousDb = $env:DB_NAME
try {
    $env:DB_NAME = $restoreDb
    uv run --locked alembic -c backend/alembic.ini current --check-heads
    if ($LASTEXITCODE -ne 0) { throw 'Unexpected restored schema revision' }
} finally {
    $env:DB_NAME = $previousDb
}
```

Для проверки чтения запусти отдельный экземпляр API на loopback с `DB_NAME=$restoreDb` и тем же `OWNER_ID`. Настройки доступа хранятся отдельно от архива БД. Проверь `/ready`, списки четырёх коллекций и чтение задачи по UUID.

## Фактическая проверка

На PostgreSQL 17.12 с pgvector 0.8.7 в отдельном временном Compose-проекте созданы один владелец, две задачи, идея, заметка и план. В набор вошли календарный и абсолютный дедлайны, связь задачи с планом и теги. При остановке и запуске PostgreSQL ответы `/health` и `/ready` прошли последовательность `200/200 → 200/503 → 200/200`.

После перезапуска PostgreSQL и после восстановления совпали полные строки всех пяти таблиц, ревизия `0002_domain`, версия расширения, ответы списков и карточек задач. Архив custom размером 15 400 байт сохранён на хосте и восстановлен в новую пустую БД. Временный архив и ресурсы тестового проекта удалены после проверки.
