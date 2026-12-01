---
id: github-to-telegram
status: draft
---

![GitHub → Telegram](/github-to-telegram.png)

# Публиковать в Telegram через git push

Посты этого канала лежат в [репозитории](https://github.com/itzephir/itzephir-pub): Markdown, картинки и история правок. GitHub Actions отправляет их в Telegram от моего личного аккаунта.

Зачем: писать в привычном редакторе, видеть diff и проверять пост перед выпуском. Подготовить черновик может и Codex.

Процесс такой:
1. Добавить `.md` в `posts/` со статусом `draft`.
2. Открыть PR — превью приходит в приватный тестовый канал.
3. Поменять статус на `published`, влить PR в `main` — пост выходит в основной канал.

Правки обновляют то же сообщение с сохранением ссылки. Главное — не менять `id` поста.

Чтобы повторить: сделайте форк, подготовьте два канала и дайте своему аккаунту права на публикацию. Получите [API-данные Telegram](https://my.telegram.org/apps), создайте отдельные сессии Telethon для превью и релизов. Секреты храните в Environments `telegram-preview` и `telegram-release`. Запустите `Telegram / Verify Access`, затем включите доставку.

В публичном репозитории черновики тоже видны всем.

[Пошаговая настройка](https://github.com/itzephir/itzephir-pub/blob/main/docs/telegram-setup.md).
