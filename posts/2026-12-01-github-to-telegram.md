---
id: github-to-telegram
status: draft
---

![GitHub → Telegram](/github-to-telegram.png)

# Публиковать в Telegram через git push

Теперь посты этого канала лежат в [репозитории](https://github.com/itzephir/itzephir-pub): Markdown, картинки и история правок. GitHub Actions отправляет их в Telegram от моего личного аккаунта.

Зачем: писать в привычном редакторе, видеть diff и проверять пост перед выпуском. Подготовить черновик может и Codex.

Процесс такой:
1. Добавляю `.md` в `posts/` со статусом `draft`.
2. Открываю PR — превью приходит в приватный тестовый канал.
3. Меняю статус на `published`, вливаю PR в `main` — пост выходит в основной канал.

Правки обновляют то же сообщение с сохранением ссылки. Главное — не менять `id` поста.

Чтобы повторить: сделай форк, подготовь два канала и дай своему аккаунту права на публикацию. Получи [API-данные Telegram](https://my.telegram.org/apps), создай отдельные сессии Telethon для превью и релизов. Секреты храни в Environments `telegram-preview` и `telegram-release`. Запусти `Telegram / Verify Access`, затем включи доставку.

В публичном репозитории черновики тоже видны всем.

[Пошаговая настройка](https://github.com/itzephir/itzephir-pub/blob/main/docs/telegram-setup.md).
