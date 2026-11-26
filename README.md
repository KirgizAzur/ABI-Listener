# ABI Sound Listener

Распознавание звуков предметов в **Arena Breakout: Infinite** в реальном времени.
Сайт слушает звук и показывает ID звуковой группы, направление и все предметы,
которые могут ей соответствовать.

- 38 звуковых групп → 189 предметов.
- 76 эталонных звуков, ~735 шаблонов.
- Режим **«ТОЛЬКО ИГРА»** на Windows: WASAPI Process Loopback, слышен только
  выбранный процесс игры (`UAGame.exe`), а не весь системный микс.
- Браузерный режим для VPS: системный звук/вкладка через `getDisplayMedia`.
- Шумоподавление, защита от хвостов и ложных срабатываний, 3 режима чувствительности.
- Автоустановщик VPS: nginx + systemd + HTTPS, домен или IP.
- Локальный запуск на Windows одним `start.bat`; если Python нет — скачается
  portable Python 3.12.

---

## Структура

```
app.py                 Flask: API и интерфейс
listener/              движок распознавания, live-захват, Windows-процессы
templates/index.html   интерфейс
static/                CSS/JS/шрифты/иконки предметов
reference/             76 эталонных OGG
catalog.json           звуки и предметы
install.sh             установщик VPS (nginx/systemd/SSL)
run_local.py           локальный сервер 127.0.0.1
start.bat              локальный запуск на Windows
tools/                 калибровка, тесты, сборка кэша, bootstrap Python
tests/                 API и проверка изоляции процессов
```

---

## 1. Локально на игровом ПК (Windows)

Достаточно Windows 10/11 и интернета для первого запуска.

1. Скачайте папку `ABI-Listener` на компьютер с игрой.
2. Запустите **`start.bat`**.
   - если Python 3.10+ установлен — создастся `.venv`;
   - если Python нет или он старее 3.10 — скачается официальный **portable Python
     3.12** в скрытую `.runtime` (первый запуск ~100 МБ) и поставит зависимости;
   - откроется `http://127.0.0.1:8756/`.
3. Запустите Arena Breakout: Infinite и дождитесь процесса `UAGame.exe`.
4. На сайте: вкладка **«ТОЛЬКО ИГРА»** → `⟳` → выбрать `UAGame.exe · ИГРА` →
   **«НАЧАТЬ СЛУШАТЬ»**.
5. Подождите ~1 секунду (прогрев WASAPI) и поднесите предмет к торговцу или
   откройте контейнер.

`UAGame.exe` обычно появляется только после входа в лобби/рейд. Если его нет —
нажмите `⟳` ещё раз.

Захват идёт из выбранного процесса через Windows WASAPI Process Loopback.
Discord, браузер, музыка и системные звуки в распознавание не попадают.
Аудио не покидает компьютер.

### Если Python не установлен

`start.bat` сам скачает portable Python 3.12. Если автоскачивание не сработало
(нет доступа к python.org), поставьте Python 3.12 с
[python.org](https://www.python.org/downloads/windows/) (64-bit, «Add python.exe
to PATH») и снова запустите `start.bat`.

Вручную:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-local.txt
.\.venv\Scripts\python.exe run_local.py
```

---

## 2. Установка на VPS (Debian/Ubuntu)

### Требования

- Debian 12+ или Ubuntu 22.04+ (Python 3.10+).
- Root (`sudo`).
- Открыты **80** и **443** (или свой HTTP-порт для IP) — и в UFW, и в
  firewall/security group панели VPS.
- Для домена: A-запись домена указывает на IP сервера **до** выпуска HTTPS.
- 1 ГБ RAM достаточно.

### Вариант A — домен + автоматический HTTPS (рекомендуется)

```bash
git clone https://github.com/KirgizAzur/ABI-Listener.git
cd ABI-Listener
sudo bash install.sh --domain abi.example.com --email you@example.com --yes
```

Итог: `https://abi.example.com/`.

Установщик:
- поставит nginx, Python, venv, `libsndfile1`, certbot;
- создаст пользователя `abi-listener`, `/opt/abi-listener`, systemd-сервис;
- соберёт кэш шаблонов;
- получит сертификат Let's Encrypt, настроит HTTPS и редирект;
- откроет 80/443 в UFW/firewalld, если они включены.

Сертификат обновляется `certbot.timer`; проверка:
`sudo certbot renew --dry-run`.

Без `--yes` установщик покажет параметры и попросит подтверждение. Если email
не указан, спросит.

### Вариант B — домен + свой сертификат

```bash
sudo bash install.sh \
  --domain abi.example.com \
  --cert /root/cert/fullchain.pem \
  --key  /root/cert/privkey.pem \
  --yes
```

Обновление сертификата — на вас.

### Вариант C — IP + HTTP

```bash
sudo bash install.sh --ip --port 80 --yes
```

Сайт: `http://IP/`.

**Важно:** Chrome не даёт удалённо захватывать экран/звук на HTTP-странице
(`getDisplayMedia` требует secure context). На IP+HTTP работают каталог, загрузка
готовых записей и API, но не удалённый live-захват. Для него нужен домен + HTTPS
или валидный сертификат на IP.

Если порт 80 занят:

```bash
sudo bash install.sh --ip --port 8080 --yes
```

### Вариант D — IP + готовый сертификат

Если есть валидный сертификат на IP (Let's Encrypt теперь умеет IP-сертификаты;
Certbot 5.4+):

```bash
sudo bash install.sh --ip \
  --cert /etc/letsencrypt/live/1.2.3.4/fullchain.pem \
  --key  /etc/letsencrypt/live/1.2.3.4/privkey.pem \
  --yes
```

### Интерактивная установка

```bash
sudo bash install.sh
```

Меню: домен + Let's Encrypt; домен + свой сертификат; домен + HTTP; IP + HTTP;
IP + свой сертификат.

### Установка одной командой после публикации

```bash
curl -fsSL https://raw.githubusercontent.com/KirgizAzur/ABI-Listener/main/install.sh \
  -o /tmp/abi-install.sh
sudo bash /tmp/abi-install.sh --domain abi.example.com --email you@example.com --yes
```

Если рядом с `install.sh` нет файлов приложения, он склонирует репозиторий.

### DNS и порты

- A-запись `abi.example.com → IP_сервера`.
- Cloudflare: на время выпуска сертификата включите «DNS only» (серое облако).
- Проверка портов:
  ```bash
  ss -ltnp | grep -E ':(80|443)\s'
  ```
- UFW:
  ```bash
  ufw allow 80/tcp
  ufw allow 443/tcp
  ```

### Что создаётся

| Что | Где |
|---|---|
| Приложение | `/opt/abi-listener` |
| venv | `/opt/abi-listener/venv` |
| systemd | `/etc/systemd/system/abi-listener.service` |
| nginx | `/etc/nginx/sites-available/abi-listener.conf` |
| логи | `journalctl -u abi-listener` |
| backend | `127.0.0.1:8790` (наружу не открыт) |
| кэш | `/opt/abi-listener/cache/` |

Nginx отдаёт `/static/` напрямую, остальное проксирует в gunicorn. Сервис работает
от пользователя `abi-listener`, backend слушает только localhost.

### Обновление

```bash
git pull
sudo bash install.sh --update --yes
```

Или установщиком в приложении:

```bash
sudo bash /opt/abi-listener/install.sh --update --yes
```

`--update` обновляет код и зависимости, не меняя nginx/SSL.

### Удаление

```bash
sudo bash /opt/abi-listener/install.sh --uninstall
```

Сертификаты в `/etc/letsencrypt` не удаляются.

### Статус

```bash
abi-listener status
abi-listener logs
abi-listener restart
journalctl -u abi-listener -n 50 --no-pager
curl -fsS https://ВАШ_ДОМЕН/api/health
```

---

## 3. Как пользоваться

- **ТОЛЬКО ИГРА** — локальный режим на игровом ПК, процесс `UAGame.exe`.
- **БРАУЗЕР** — для VPS/удалённого доступа: «Включить захват» → выбрать **весь
  экран** → включить **«Поделиться системным звуком»**. Chrome/Edge не умеют
  захватывать звук одного процесса — только весь микс или вкладку.
- **Распознавание** — ID, направление, уверенность, предметы; история до перезагрузки.
- **Каталог** — 38 звуков, превью «поднят/положить», предметы по размерам.
- **Проверить запись** — WAV/OGG/MP3/FLAC; работает и на VPS без HTTPS-захвата.
- **Настройки** — чувствительность (Осторожный/Баланс/Чувствительный), громкость.

### Почему «только игра» не работает на VPS

WASAPI Process Loopback — Windows API. На Linux/VPS его нет. Chrome не даёт
веб-странице выбрать конкретный процесс для аудиозахвата. Поэтому:

- на VPS — браузерный захват системного микса;
- на игровом ПК — `start.bat` и режим «ТОЛЬКО ИГРА».

---

## 4. Как это работает

```
WAV/OGG → mono 48 kHz → high-pass → spectral denoise → log-mel 64
       → patches 43/64/149 ms → cosine vs ~735 templates
       → top-1/top-2 per frame → candidate + hysteresis
       → strong / persistent → NMS хвостов → live-трекер → предметы
```

- Патчи, а не MFCC: сохраняются высокочастотные различия материалов.
- L2-нормализация патча убирает зависимость от громкости.
- Шумоподавление оценивает фон по тихим STFT-кадрам, защищая атаку.
- Live-трекер отбрасывает кандидатов <35 мс, короткие хвосты после уже
  найденного звука и дубли; полный звук показывается сразу.

### Тесты

```powershell
.\.venv\Scripts\python.exe tests\test_api.py
.\.venv\Scripts\python.exe tools\bench.py
.\.venv\Scripts\python.exe tests\test_capture.py   # слышно звуки
```

Ожидаемо: self **76/76**, live-first **0/76** ошибок/пропусков, шум/музыка/удары/
тоны — **0** ложных.

---

## 5. Если что-то не работает

**502**
```bash
systemctl status abi-listener
journalctl -u abi-listener -n 80 --no-pager
curl -fsS http://127.0.0.1:8790/api/health
```

**HTTPS не выпустился**
- A-запись уже на сервер? Уберите лишнюю AAAA-запись.
- Порт 80 открыт в UFW и security group?
- Cloudflare в DNS only?
- Повтор:
  ```bash
  certbot certonly --webroot -w /var/www/html -d DOMAIN --email EMAIL --agree-tos
  nginx -t && systemctl reload nginx
  ```

**Порт 80/443 занят**
```bash
ss -ltnp | grep -E ':(80|443)\s'
```

**Игра не найдена**
`UAGame.exe` появляется после входа в лобби/рейд; нажмите `⟳`.
`GameLoader.exe` — лаунчер, звук идёт из `UAGame.exe`.

**Браузер не даёт звук**
«Весь экран» + «Поделиться системным звуком»; на HTTP удалённый захват не работает.

**Нет звука в локальном режиме**
- звук игры не в 0;
- античит может запрещать loopback для защищённого процесса — обход не делаем;
- проверьте `http://127.0.0.1:8756/api/health` и журнал.

**Python 3.9**
Нужен 3.10+; обновите ОС или поставьте Python 3.12.

---

## 6. Приватность и безопасность

- Локальный режим: звук не покидает компьютер.
- VPS/браузерный режим: 1.5-секундные фрагменты уходят на ваш сервер.
- Приложение не читает память игры, не внедряет DLL, не перехватывает сеть и не
  эмулирует ввод. Оно слушает только звук.
- Backend слушает `127.0.0.1`, наружу открыт только nginx.
- Секретов в репозитории нет; `.env` в `.gitignore`.

---

## 7. Данные и лицензия

- `catalog.json` — 38 групп / 189 предметов, версия `1.0.0.151.4`.
- `reference/` — 76 OGG, `static/icons/` — 189 PNG.
- Код — MIT ([LICENSE](LICENSE)).
- Звуки, иконки и данные принадлежат игре/сообществу; в MIT не входят.

Если игра обновит звуки: замените файлы в `reference/` с теми же именами, удалите
`cache/templates_v*.npz`, перезапустите сервис (или `python tools/build_cache.py`).

---

## 8. Публикация репозитория (для владельца)

```bash
cd ABI-Listener
git init
git add .
git commit -m "ABI Sound Listener 2.0.3"
git branch -M main
git remote add origin https://github.com/KirgizAzur/ABI-Listener.git
git push -u origin main
```

Если на GitHub уже есть README/файлы, сначала `git pull --rebase origin main`.
После пуша команды установки из раздела 2 начнут работать с GitHub.
