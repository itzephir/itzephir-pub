# Подключение и обслуживание Telegram

Доставка настроена для nightly и основного канала через отдельные GitHub
Environments. При замене аккаунта, канала или CI-сессии сначала проверь доступ
через `Telegram / Verify Access`, затем включай соответствующую доставку.

## Каналы и аккаунт

- Релизный канал: `@itzephirpub`.
- Nightly: приватный канал с названием `itzephir_pub_nightly`; название не означает
  существование публичного `@username`. Для него нужен числовой ID `-100…`.
- Личный аккаунт должен иметь права администратора с возможностью публикации и
  редактирования в обоих каналах.
- Включи подписи и показ профилей авторов. Убедись, что личный профиль доступен
  среди авторов сообщения. Издатель проверяет это перед отправкой.

Используется MTProto/Telethon, а не токен бота. Получи свои `api_id` и `api_hash`
на [my.telegram.org/apps](https://my.telegram.org/apps).

Для `telegram-preview` и `telegram-release` настроены **отдельные авторизованные
StringSession** того же личного аккаунта. Они являются двумя устройствами
Telegram. При перевыпуске создай новые независимые авторизации и загрузи их прямо
в Secrets. Не копируй сессию локального MCP в CI и не дели одну авторизацию между
параллельными машинами. Сессии нельзя коммитить или вставлять в PR.

## GitHub Environments

В Settings → Environments создай:

| Environment | Назначение |
| --- | --- |
| `telegram-preview` | Превью постов из PR |
| `telegram-release` | Публикации и правки из `main` |

В каждом environment задай secrets:

| Secret | Значение |
| --- | --- |
| `TELEGRAM_API_ID` | Числовой ID Telegram-приложения |
| `TELEGRAM_API_HASH` | API hash приложения |
| `TELEGRAM_SESSION_STRING` | Отдельная сессия личного аккаунта для этого environment |

И environment variables:

| Variable | Значение |
| --- | --- |
| `TELEGRAM_CHAT_ID` | `@itzephirpub` в release, числовой ID приватного nightly в preview |
| `TELEGRAM_EXPECTED_USER_ID` | Числовой ID твоего личного аккаунта, одинаковый в обоих environment |

Доступ к environment можно ограничить веткой `main`: доверенная отправка превью
тоже запускается через `workflow_run` на `main`. Саму PR-ветку добавлять к списку
разрешённых веток environment не нужно.

`GITHUB_TOKEN` выдаётся самим Actions; отдельный GitHub PAT не требуется.
У jobs доставки есть `contents: write` для реестра в `telegram-state` и нет
необходимости пушить изменения в `main`.

## Проверка входа из GitHub Actions

Перед включением отправки запусти `Telegram / Verify Access` на `main` для каждого
environment. Этот workflow подключается к Telegram именно с GitHub runner,
проверяет личный аккаунт, права на целевой канал и возможность выбора личного
автора. Сообщения не отправляются, реестр публикаций не меняется.

```sh
gh workflow run telegram-verify.yml --ref main -f environment=telegram-preview
gh workflow run telegram-verify.yml --ref main -f environment=telegram-release
```

Успешный результат содержит `authorized: true`, `personal_account: true` и
`delivery_attempted: false`. Значения секретов в вывод не попадают. Проверка
работает и при выключенных переключателях доставки.

## Включение

1. В Settings → Secrets and variables → Actions → Variables добавь **repository
   variable** `TELEGRAM_PREVIEW_ENABLED=true`.
2. Обнови PR с черновиком и проверь, что превью пришло в nightly с правильным автором.
3. Проверь список `published` постов в `main`: первый релиз отправит все ещё не
   зарегистрированные посты с этим статусом.
4. Добавь **repository variable** `TELEGRAM_RELEASE_ENABLED=true`.
5. Запусти `Posts / Release` вручную на `main` либо влей готовый пост.

Переключатели должны находиться именно среди repository variables, поскольку
они управляют условиями запуска jobs. Отключение — удалить переменную или задать
ей `false`. Полное прекращение доступа также требует отзыва CI-сессий в Telegram
→ Настройки → Устройства.

Состояние доставки хранится в ветке `telegram-state`, в файле
`publication-state.json`. Это служебная ветка, её не нужно вливать в `main` или
удалять. Она основана на `main` первого включённого запуска, но её код никогда не
используется для исполнения workflows.

Локальные тесты проверяют сборку, авторство и поведение при сбоях с подменёнными
отправителем и хранилищем. Вход из runner подтверждается workflow проверки доступа;
полный путь публикации проверяется отдельным PR с тестовым постом.
