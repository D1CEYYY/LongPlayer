# LongPlayer

**Видеоплеер для Windows, сделанный для длинных видео: от 2 до 10 часов, до 4K.**
Скриншоты, GIF и вырезание фрагментов, загрузка по ссылке с YouTube, Instagram и X, просмотр и управление с телефона по Wi‑Fi.

*A Windows video player built for very long videos (2–10 hours, up to 4K): screenshots, GIFs, clip cutting, downloads from YouTube, Instagram and X, and phone access over Wi‑Fi. [English below](#english).*

![LongPlayer: вырезание фрагмента](docs/player.png)

![Главный экран](docs/home.png)

## Что умеет

- **Длинные видео.** Помнит, где ты остановился, перематывает по кадру, секунде, минуте или 10 минут, есть закладки и поиск смены сцен.
- **Снимки и клипы.** Скриншот кадра, запись момента, вырезание фрагмента в MP4 или GIF, обрезка кадра, замедление, вертикальный формат для Reels и TikTok, серия кадров.
- **Загрузка по ссылке.** YouTube, Instagram, X (Twitter): по умолчанию в лучшем качестве, можно выбрать 1080p, 720p или только звук. Для видео, которые открываются только после входа, можно войти в свой аккаунт.
- **Телефон.** Сканируешь QR‑код, и телефон в той же сети Wi‑Fi видит выбранные папки, скачивает и смотрит видео, управляет плеером и отправляет ссылки на загрузку.
- **Роллер клавиатуры.** Поворот перематывает видео, нажатие ставит на паузу. Шаг настраивается. Проверено на AULA F75.
- **Внешний вид.** Тёмное оформление с эффектом матового стекла, который можно выключить.
- **Субтитры** из файлов `.srt` и `.vtt`, мини‑окно поверх других программ, увеличение картинки колесом мыши.

## Установка

Нужны Windows 10 или 11 (64‑бит) и [Python 3.12](https://www.python.org/downloads/windows/). Для загрузок с YouTube нужен ещё [Node.js](https://nodejs.org/) 22 или новее.

1. Нажми **Code → Download ZIP** и распакуй архив.
2. Запусти `install.bat`.

Установщик скачает нужные библиотеки (около 330 МБ после распаковки), соберёт программу в папку `LongPlayer` в твоём профиле, поставит значок на рабочий стол и добавит плеер в меню «Открыть с помощью».

Чтобы удалить программу, сначала выключи в окне «Телефон» пункт «Включать вместе с Windows», затем удали папку `LongPlayer` и значок.

## Горячие клавиши

| Клавиша | Действие | Клавиша | Действие |
|---|---|---|---|
| Пробел | Пауза | S | Скриншот |
| ← → | 5 секунд | R | Начать или закончить запись |
| Shift + ← → | 1 минута | X | Вырезать фрагмент |
| Ctrl + ← → | 10 минут | G | Фрагмент в GIF |
| , . | По кадру | B | Закладка |
| F | На весь экран | Ctrl + V | Скачать по ссылке из буфера |

Полный список есть в плеере: клавиша F1.

## Безопасность и личные данные

- Телефон видит только те папки и файлы, которые ты сам открыл, и только по ссылке с секретным кодом. Соединение идёт по обычному HTTP внутри домашней сети, поэтому не включай доступ в чужих сетях Wi‑Fi.
- Пароли от Instagram и X плеер не видит. Вход хранится на этом компьютере и зашифрован средствами Windows.
- Скачивай только свои видео или те, на которые есть разрешение автора, и соблюдай правила сайтов.

## English

LongPlayer is a Windows 10/11 video player for multi‑hour videos.

- Resumes where you stopped, frame‑accurate stepping, bookmarks, scene search
- Screenshots, GIF export, clip cutting, cropping, slow motion, vertical 1080×1920 export
- Downloads from YouTube, Instagram and X at the best quality via yt-dlp
- Phone access over Wi‑Fi with a QR code: browse shared folders, watch, download, remote control
- Keyboard volume knob as a jog wheel (tested with AULA F75)
- Dark interface with an optional frosted glass effect

The interface is in Russian.

**Install:** get [Python 3.12](https://www.python.org/downloads/windows/) (and [Node.js](https://nodejs.org/) 22+ for YouTube downloads), download this repository as a ZIP, unpack it and run `install.bat`.

Only download videos you own or have permission to use, and follow each site's terms.

## Лицензия / License

[GPL-3.0](LICENSE). Плеер использует [PyQt6](https://www.riverbankcomputing.com/software/pyqt/), [FFmpeg](https://ffmpeg.org/) через [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg), [yt-dlp](https://github.com/yt-dlp/yt-dlp) и [segno](https://github.com/heuer/segno). Они скачиваются при установке и распространяются по своим лицензиям.

Кадры на снимках экрана: *Big Buck Bunny*, © Blender Foundation, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
