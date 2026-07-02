# Telegram-бот аналитики продавцов WB и Ozon

Коммерческий MVP SaaS-бота: клиент подключает API WB/Ozon, бот присылает отчеты по продажам, остаткам и проблемным товарам.

Первая версия строго read-only: проект не меняет цены, остатки, карточки, рекламу, заказы или другие данные на маркетплейсах.

## Что умеет бот

- `/start` - регистрация Telegram-пользователя
- `/help` - список команд
- `/today` - продажи сегодня
- `/yesterday` - продажи вчера
- `/week` - продажи за 7 дней
- `/month` - продажи за 30 дней
- `/stocks` - текущие остатки
- `/lowstock` - низкие остатки
- `/dead` - товары без продаж за 30 дней
- `/top` - топ товаров
- `/report` - сводный отчет
- `/admin_clients` - список клиентов, только для админа
- `/admin_extend <client_id> <days>` - продлить подписку, только для админа

## 1. Локальный запуск на Windows

Установите Python 3.12 и PostgreSQL.

В папке проекта выполните:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 2. Как создать Telegram-бота через BotFather

1. В Telegram откройте `@BotFather`.
2. Отправьте команду `/newbot`.
3. Задайте имя и username бота.
4. BotFather выдаст токен. Его нужно записать в `.env` как `BOT_TOKEN`.

Токен нельзя отправлять в чат и нельзя хранить в коде.

## 3. Как создать `.env`

Скопируйте пример:

```powershell
copy .env.example .env
```

Создайте ключ шифрования:

```powershell
python -m app.cli generate_key
```

Вставьте результат в `.env`:

```env
CREDENTIALS_ENCRYPTION_KEY=сюда_вставить_ключ
```

Заполните также:

```env
BOT_TOKEN=токен_от_BotFather
ADMIN_TELEGRAM_IDS=ваш_telegram_user_id
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/tg_seller_bot
```

`.env` уже добавлен в `.gitignore`.

## 4. Как подключить PostgreSQL

Создайте базу, например `tg_seller_bot`.

Пример строки подключения:

```env
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/tg_seller_bot
```

Если у вас другой пользователь, пароль или порт, замените их в строке.

## 5. Как запустить миграции

После заполнения `.env` выполните:

```powershell
alembic upgrade head
```

Это создаст таблицы:

`users`, `clients`, `subscriptions`, `marketplace_accounts`, `api_credentials`, `products`, `stock_snapshots`, `sales`, `sync_logs`, `alerts`, `usage_logs`.

## 6. Как добавить первого клиента

Для WB:

```powershell
python -m app.cli create_client --name "Клиент 1" --telegram-user-id 123456789 --marketplace wb --account-name "WB основной" --wb-token "WB_API_TOKEN" --subscription-days 30
```

Если нужны остатки FBS по складам продавца, добавьте ID складов WB через запятую:

```powershell
python -m app.cli create_client --name "Клиент 1" --telegram-user-id 123456789 --marketplace wb --account-name "WB основной" --wb-token "WB_API_TOKEN" --wb-fbs-warehouse-ids "12345,67890" --subscription-days 30
```

Для Ozon:

```powershell
python -m app.cli create_client --name "Клиент 1" --telegram-user-id 123456789 --marketplace ozon --account-name "Ozon основной" --ozon-client-id "OZON_CLIENT_ID" --ozon-api-key "OZON_API_KEY" --subscription-days 30
```

API-ключи будут сохранены в базе в зашифрованном виде.

## 7. Как загрузить данные

Перед отчетами нужно выполнить синхронизацию:

```powershell
python -m app.cli sync_all_clients
```

Для ежедневных задач можно использовать cron/планировщик или встроенный планировщик:

```powershell
python -m app.cli run_scheduler
```

Отдельные команды:

```powershell
python -m app.cli send_daily_reports
python -m app.cli check_low_stock_alerts
python -m app.cli check_subscriptions
```

## 8. Как запустить бота

```powershell
python -m app.run
```

Команда запускает Telegram-бота и FastAPI health endpoint:

```text
http://127.0.0.1:8000/health
```

## 9. Как проверить `/report`

1. Запустите миграции.
2. Добавьте клиента.
3. Выполните `python -m app.cli sync_all_clients`.
4. Запустите `python -m app.run`.
5. В Telegram отправьте боту `/report`.

Если данных еще нет, бот честно напишет, что продаж или остатков пока нет.

## 10. Деплой на Amvera

В проекте есть `Dockerfile` и `amvera.yml`.

На Amvera:

1. Создайте приложение.
2. Создайте PostgreSQL.
3. В переменных/секретах приложения задайте значения из `.env`: `BOT_TOKEN`, `ADMIN_TELEGRAM_IDS`, `DATABASE_URL`, `CREDENTIALS_ENCRYPTION_KEY`.
4. Загрузите проект в репозиторий Amvera или подключите GitHub.
5. После сборки выполните миграцию `alembic upgrade head` в консоли приложения.
6. Добавьте первого клиента командой `python -m app.cli create_client ...`.
7. Запустите приложение. По умолчанию стартует `python -m app.run`.

## 11. ProxyAPI

AI-сводка необязательна.

Если `PROXYAPI_KEY` пустой, бот работает без AI.

Если нужен AI-вывод в сводном отчете:

```env
PROXYAPI_KEY=ваш_ключ
PROXYAPI_MODEL=gpt-4o-mini
```

## Важные ограничения MVP

- Бот берет отчеты из локальной базы после синхронизации.
- Поддержка нескольких клиентов уже есть, но Telegram-команды владельца берут первый активный клиент с действующей подпиской.
- API-клиенты используют read-only методы маркетплейсов.
- В логах настроено маскирование токенов и API-ключей.

## WB API: безопасная логика подключения

Перед подключением WB нужно определить задачу и создать токен под нужные категории. Для текущего MVP используются только read-only задачи:

- карточки: категория `Content`, endpoint `POST https://content-api.wildberries.ru/content/v2/get/cards/list`;
- остатки WB-складов: категория `Analytics`, endpoint `POST https://seller-analytics-api.wildberries.ru/api/analytics/v1/stocks-report/wb-warehouses`;
- остатки FBS: категория `Marketplace`, endpoint `POST https://marketplace-api.wildberries.ru/api/v3/stocks/{warehouseId}`;
- продажи: категория `Statistics`, endpoint `GET https://statistics-api.wildberries.ru/api/v1/supplier/sales`.

Что важно:

- токен создается в личном кабинете WB;
- лучше использовать отдельный read-only токен под конкретные задачи;
- токен передается только в header `Authorization: <token>`;
- полный токен нельзя писать в Telegram, README, логи или ошибки;
- при `401` проверьте сам токен;
- при `403` или `406` проверьте категорию токена и права;
- при `404` проверьте endpoint или готовность taskId-отчета;
- при `429` нужно ждать, а не создавать новые запросы по кругу;
- при `5xx` проблема на стороне WB, повторять позже.

Код WB-клиента не подбирает endpoints вслепую: разрешенные WB endpoints описаны в `app/services/wb_client.py`. Если метод WB возвращает `taskId`, нельзя создавать новый отчет при ожидании или rate limit: нужно сохранить `taskId`, проверять статус и скачивать отчет только после `done`.
