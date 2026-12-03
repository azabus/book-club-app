workspace "Переплёт — прототип" "Фактическая сборка этапа Прототип: C4 L1 и L2" {
    model {
        organizer = person "Организатор" "Создаёт клуб, голосование, завершает его и назначает встречу."
        participant = person "Участник / новый участник" "Вступает, голосует, пишет рецензии, открывает трекер."
        messenger = softwareSystem "Внешний мессенджер" "Привычный чат клуба; только переход по ссылке, без API." "External"
        bookclub = softwareSystem "Переплёт" "Организация книжных клубов и личный трекер" {
            browser = container "Веб-интерфейс" "Формы, голосование, отображение встречи и трекера; HTML отдаётся API и выполняется в браузере" "HTML / CSS / JavaScript"
            api = container "Веб-сервер и API" "Авторизация, членство, бизнес-правила, сохранение данных, статический HTML" "Python / FastAPI / Uvicorn"
            db = container "Хранилище" "Клубы, книги, голоса, встречи, рецензии и публикации" "PostgreSQL 16 (SQLite для резервного запуска)" "Database"
        }
        organizer -> bookclub "Организует встречи и выбор книги" "HTTPS / HTTP локально"
        participant -> bookclub "Участвует в клубе и ведёт трекер" "HTTPS / HTTP локально"
        participant -> messenger "Обсуждает книги вне сервиса" "HTTPS"
        organizer -> messenger "Общается с клубом вне сервиса" "HTTPS"
        organizer -> browser "Открывает страницы и формы" "HTTPS / HTTP локально"
        participant -> browser "Голосует, пишет и читает рецензии" "HTTPS / HTTP локально"
        browser -> api "Отправляет запросы, получает HTML и JSON" "HTTP(S), REST JSON"
        api -> db "Читает и транзакционно сохраняет данные" "PostgreSQL TCP 5432 / TLS; SQLite — файл"
        browser -> messenger "Переход по сохранённой ссылке (не интеграция)" "HTTPS"
    }
    views {
        systemContext bookclub "Context" "C4 L1: роли, система и внешнее общение" {
            include *
            autolayout lr
        }
        container bookclub "Containers" "C4 L2: браузерный интерфейс, сервер, хранилище" {
            include *
            autolayout lr
        }
        styles {
            element "Person" {
                shape Person
            }
            element "Software System" {
                background #345944
                color #ffffff
            }
            element "Container" {
                background #54765b
                color #ffffff
            }
            element "External" {
                background #777777
                color #ffffff
            }
            element "Database" {
                shape Cylinder
            }
        }
    }
}
