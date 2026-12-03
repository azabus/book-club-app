# Бесплатное развёртывание — Render + Neon

Предложенная схема: GitHub хранит код, Render запускает один Docker web service с FastAPI (отдаёт HTML и API), Neon хранит PostgreSQL. Браузер обращается к Render через HTTPS, сервер к Neon через TLS. Данные не лежат на диске Render. GitHub Pages один не подходит: не исполняет Python. Отдельный воркер прежних квестов в этой конфигурации не запускается.

## 1. GitHub

Распакуйте архив. Откройте существующий репозиторий вашей команды, создайте ветку `prototype` или обновите основную после проверки. Перенесите файлы (с сохранением скрытых `.gitignore`, `.dockerignore`), не копируя `.git` из другого проекта. `git add .`, `git commit -m "Prototype: integrated book club flow"`, `git push`. Если репозитория ещё нет — создайте на https://github.com/new и следуйте инструкции GitHub. Не добавляйте `.env`, дампы, пароль Neon или личные данные.

## 2. Neon — база данных

1. https://console.neon.tech/ → Sign up → New project → Free, имя `bookclub`, регион близкий к Render, PostgreSQL 16 если доступен. Можно оставить имя БД по умолчанию.
2. Connect → Connection string → Direct connection (не pooled; hostname без `-pooler`). Скопируйте полный URL вида `postgresql://USER:PASSWORD@HOST/DB?sslmode=require` (реальная строка только в вашем кабинете). Не публикуйте URL.
3. Не создавайте таблицы вручную: при старте приложение выполнит `CREATE TABLE IF NOT EXISTS` и добавит демо-данные. Neon SQL Editor: `SELECT count(*) FROM bc_users;` после запуска. Рецензии — `SELECT id, usr, book FROM bc_reviews;`.

## 3. Render — сайт

1. https://dashboard.render.com/ → New → Web Service → подключить GitHub и выбрать репозиторий/ветку.
2. Name: любое доступное (например `bookclub-prototype`), Language/Runtime: Docker; Root Directory: оставить пустым, Dockerfile Path: `./Dockerfile`; Instance Type: Free. Health Check Path: `/health`.
3. Environment Variables: `DSN` = строка Neon; `SESSION_SECRET` = длинное случайное значение (можно создать `python -c "import secrets; print(secrets.token_hex(32))"`). Не вставляйте секреты в код. Демо-пароль по умолчанию показан в UI; публичный стенд только для тестовых данных.
4. Deploy Web Service. Альтернативно New → Blueprint, подключите репозиторий с `render.yaml`, заполните DSN, секрет сгенерируется. Выберите один способ, не оба.
5. После успешной сборки Render покажет настоящий адрес `https://<имя>.onrender.com`. Откройте его и `/health`: ожидается `{"status":"ok","database":"postgresql"}`. Войдите, пройдите два сценария, затем перезагрузите страницу и убедитесь, что запись осталась. Для теста: `BASE_URL=https://ВАШ-АДРЕС.onrender.com python tests/prototype_api.py`. Сохраните JSON в отдельный файл, добавьте новый прогон в results.yaml (не заменяйте старый).
6. Если ошибка запуска — Logs: проверьте DSN, TLS, регион и пароль. Если health = sqlite — DSN не настроен, исправьте, не используйте этот облачный стенд. Если первый запрос медленный — дождитесь запуска и повторите. Облачная БД не зависит от перезапуска Render.

## Ограничения бесплатных тарифов (проверено по документации 03.12.2026)

- Render Free засыпает через 15 минут простоя, первый запрос после простоя может занять около минуты; 750 часов Free в месяц на workspace. https://render.com/docs/free ; https://render.com/docs/your-first-deploy ; https://render.com/docs/docker .
- Neon Free имеет квоты на объём данных и вычисления; по обновлению 02.10.2026 — до 1 GB на проект, действующие лимиты сверяйте в кабинете. https://neon.com/blog/neon-free-plan-1-gb-per-project ; https://neon.com/docs/connect/connect-from-any-app .
- Бесплатный Render PostgreSQL не выбран из-за истечения базы на бесплатном плане. Перед защитой откройте сайт заранее. Локальный Docker/SQLite — резерв. Услуги не были созданы в аккаунтах команды, реальный адрес ещё не существует; условия регистрации и тарифы могут меняться.

## План MVP

Настоящие пользователи: убрать демо-пароль из UI/seed публичного окружения, добавить ограничение запросов и управление сессиями, миграции схемы, резервные копии Neon, хранение фото отдельно в объектном хранилище, наблюдаемость и пилот на одном клубе. Сейчас это прототип, не сервис для конфиденциальных рецензий реальных пользователей.
