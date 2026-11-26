#!/usr/bin/env bash
# ABI Sound Listener — installer for Debian/Ubuntu VPS.
#
# Installs the actual Flask application (not a template/stub):
#   Python venv, systemd service, nginx site, HTTPS, template cache.
set -Eeuo pipefail

APP_NAME="abi-listener"
APP_DIR="/opt/abi-listener"
SERVICE_NAME="abi-listener"
SERVICE_USER="abi-listener"
REPO_URL="${ABI_REPO_URL:-https://github.com/KirgizAzur/ABI-Listener.git}"
VENV="$APP_DIR/venv"
UNIT="/etc/systemd/system/${SERVICE_NAME}.service"
NGINX_CONF="/etc/nginx/sites-available/${APP_NAME}.conf"
NGINX_LINK="/etc/nginx/sites-enabled/${APP_NAME}.conf"
BACKEND_PORT="${ABI_BACKEND_PORT:-8790}"

DOMAIN=""
EMAIL=""
IP=""
MODE=""
CERT_FILE=""
KEY_FILE=""
LISTEN_PORT=""
HTTP_ONLY=0
ASSUME_YES=0
ACTION="install"
SRC=""
TMP_SRC=""

if [[ -t 1 ]]; then
    RED=$'\e[31m'; GREEN=$'\e[32m'; YELLOW=$'\e[33m'; CYAN=$'\e[36m'
    BOLD=$'\e[1m'; RESET=$'\e[0m'
else
    RED=""; GREEN=""; YELLOW=""; CYAN=""; BOLD=""; RESET=""
fi

msg()  { printf '%s\n' "${YELLOW}$*${RESET}"; }
ok()   { printf '%s\n' "${GREEN}✓ $*${RESET}"; }
warn() { printf '%s\n' "${YELLOW}⚠ $*${RESET}" >&2; }
die()  { printf '%s\n' "${RED}✗ $*${RESET}" >&2; exit 1; }

cleanup() {
    if [[ -n "${TMP_SRC:-}" && -d "$TMP_SRC" ]]; then
        rm -rf "$TMP_SRC"
    fi
}
trap cleanup EXIT

usage() {
    cat <<'EOF'
ABI Sound Listener — установка на Debian/Ubuntu VPS

  sudo bash install.sh
      Интерактивный установщик (домен/IP, HTTPS, подтверждение).

  sudo bash install.sh --domain example.com --email you@example.com --yes
      Домен + автоматический HTTPS (Let's Encrypt).

  sudo bash install.sh --domain example.com --http --yes
      Домен без HTTPS (live-захват в браузере на HTTP не работает).

  sudo bash install.sh --domain example.com --cert /path/fullchain.pem --key /path/privkey.pem --yes
      Домен + готовый сертификат.

  sudo bash install.sh --ip --port 80 --yes
      Сайт по IP на HTTP. Каталог/загрузка работают; удалённый live-захват
      требует HTTPS (домен или валидный сертификат на IP).

  sudo bash install.sh --ip --cert /path/fullchain.pem --key /path/privkey.pem --yes
      IP + готовый сертификат.

  sudo bash install.sh --update [--yes]
      Обновить код приложения, не меняя nginx/SSL.

  sudo bash install.sh --uninstall [--yes]
      Удалить сервис, nginx-конфиг и /opt/abi-listener.

  sudo bash install.sh --status
      Статус сервиса и health-check.

Параметры:
  --domain DOMAIN   домен
  --email EMAIL     email для Let's Encrypt
  --ip              режим IP
  --port PORT       HTTP-порт для IP (по умолчанию 80)
  --http            без HTTPS
  --cert PATH       fullchain.pem
  --key PATH        privkey.pem
  --repo URL        другой git-репозиторий
  --yes, -y         без вопросов (нужен режим/действие)
  --help, -h        справка
EOF
}

need_root() {
    [[ "${EUID:-$(id -u)}" -eq 0 ]] || die "Запустите от root: sudo bash install.sh"
}

need_tty() {
    [[ -t 0 ]] || die "Нет терминала. Передайте параметры (--domain/--ip/--yes)."
}

ask() {
    local __var="$1" __prompt="$2" __default="${3:-}" __ans=""
    if [[ -n "$__default" ]]; then
        read -r -p "${__prompt} [${__default}]: " __ans || true
    else
        read -r -p "${__prompt}: " __ans || true
    fi
    [[ -z "$__ans" ]] && __ans="$__default"
    printf -v "$__var" '%s' "$__ans"
}

ask_yes() {
    local __ans=""
    read -r -p "$1 [y/N]: " __ans || true
    [[ "$__ans" =~ ^[Yy]$ ]]
}

valid_domain() {
    [[ "$1" =~ ^([A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}$ ]]
}

valid_ip() {
    local ip="$1" octet
    local -a octets
    [[ "$ip" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || return 1
    local IFS='.'
    read -r -a octets <<< "$ip"
    for octet in "${octets[@]}"; do
        ((10#$octet <= 255)) || return 1
    done
    return 0
}

detect_ip() {
    local ip=""
    if command -v ip >/dev/null 2>&1; then
        ip="$(ip route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}' || true)"
    fi
    if [[ -z "$ip" ]]; then
        ip="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
    fi
    printf '%s' "$ip"
}

port_busy() {
    local p="$1"
    command -v ss >/dev/null 2>&1 || return 1
    ss -H -ltn "sport = :${p}" 2>/dev/null | grep -q .
}

pick_backend_port() {
    local p=""
    if [[ -f "$UNIT" ]]; then
        p="$(grep -oP -- '--bind 127\.0\.0\.1:\K[0-9]+' "$UNIT" 2>/dev/null | head -n1 || true)"
        if [[ -n "$p" ]]; then
            BACKEND_PORT="$p"
            return 0
        fi
    fi
    for p in $(seq 8790 8810); do
        if ! port_busy "$p"; then
            BACKEND_PORT="$p"
            return 0
        fi
    done
    die "Нет свободного backend-порта 8790-8810."
}

apt_install() {
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y --no-install-recommends "$@"
}

ensure_packages() {
    local pkgs=(python3 python3-venv python3-pip nginx curl ca-certificates tar rsync git iproute2 util-linux libsndfile1)
    local missing=() p
    for p in "${pkgs[@]}"; do
        dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p")
    done
    if ((${#missing[@]})); then
        msg "Устанавливаю системные пакеты: ${missing[*]}"
        apt_install "${missing[@]}"
    fi
    python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' \
        || die "Нужен Python 3.10+. Используйте Debian 12 / Ubuntu 22.04+."
}

resolve_source() {
    local force_clone="${1:-0}" script_dir=""
    if [[ "$force_clone" -eq 0 && -n "${BASH_SOURCE[0]:-}" ]]; then
        script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || true)"
        if [[ -n "$script_dir" && -f "$script_dir/app.py" ]]; then
            if [[ ! -d "$APP_DIR" || "$(readlink -f "$script_dir")" != "$(readlink -f "$APP_DIR")" ]]; then
                SRC="$script_dir"
                return 0
            fi
        fi
    fi
    command -v git >/dev/null 2>&1 || die "Нужен git."
    TMP_SRC="$(mktemp -d)"
    msg "Скачиваю ${REPO_URL} ..."
    git clone --depth 1 "$REPO_URL" "$TMP_SRC/repo" >/dev/null 2>&1 \
        || die "Не удалось скачать репозиторий."
    SRC="$TMP_SRC/repo"
}

sync_app() {
    [[ -f "$SRC/app.py" ]] || die "В источнике нет app.py: $SRC"
    mkdir -p "$APP_DIR"
    rsync -a --delete \
        --exclude='.git' --exclude='.venv' --exclude='venv' --exclude='.runtime' \
        --exclude='cache' --exclude='__pycache__' --exclude='*.pyc' --exclude='.ruff_cache' \
        "$SRC"/ "$APP_DIR"/
    mkdir -p "$APP_DIR/cache"
}

setup_user() {
    if ! id "$SERVICE_USER" >/dev/null 2>&1; then
        useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$SERVICE_USER" 2>/dev/null \
            || die "Не удалось создать пользователя $SERVICE_USER."
    fi
    chown -R "$SERVICE_USER:$SERVICE_USER" "$APP_DIR"
    chmod 755 "$APP_DIR"
    chmod 775 "$APP_DIR/cache"
}

setup_venv() {
    if [[ ! -x "$VENV/bin/python" ]]; then
        msg "Создаю venv..."
        python3 -m venv "$VENV"
    fi
    "$VENV/bin/python" -m pip install --upgrade pip --disable-pip-version-check -q
    msg "Устанавливаю Python-зависимости..."
    "$VENV/bin/python" -m pip install --disable-pip-version-check -r "$APP_DIR/requirements.txt"
}

as_app() {
    if command -v runuser >/dev/null 2>&1; then
        runuser -u "$SERVICE_USER" -- "$@"
    else
        sudo -u "$SERVICE_USER" -- "$@"
    fi
}

build_cache() {
    chown -R "$SERVICE_USER:$SERVICE_USER" "$APP_DIR"
    if [[ -f "$APP_DIR/tools/build_cache.py" ]]; then
        msg "Собираю кэш шаблонов..."
        as_app "$VENV/bin/python" "$APP_DIR/tools/build_cache.py" \
            || warn "Кэш не собрался; приложение соберёт его при старте."
    fi
}

write_service() {
    cat > "$UNIT" <<EOF
[Unit]
Description=ABI Sound Listener
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_USER}
WorkingDirectory=${APP_DIR}
Environment=PYTHONUNBUFFERED=1
Environment=ABI_DISABLE_LOCAL=1
ExecStart=${VENV}/bin/gunicorn --workers 1 --threads 4 --bind 127.0.0.1:${BACKEND_PORT} --timeout 120 --graceful-timeout 30 --access-logfile - --error-logfile - app:app
Restart=always
RestartSec=3
TimeoutStopSec=15
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=true
ReadWritePaths=${APP_DIR}/cache
LimitNOFILE=4096

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || true
}

restart_backend() {
    systemctl restart "$SERVICE_NAME"
    for _ in $(seq 1 20); do
        if curl -fsS --max-time 2 "http://127.0.0.1:${BACKEND_PORT}/api/health" >/dev/null 2>&1; then
            ok "Приложение отвечает на 127.0.0.1:${BACKEND_PORT}"
            return 0
        fi
        sleep 1
    done
    journalctl -u "$SERVICE_NAME" -n 40 --no-pager || true
    die "Сервис ${SERVICE_NAME} не запустился."
}

write_http_config() {
    local name="$1" port="$2"
    mkdir -p /etc/nginx/sites-available /etc/nginx/sites-enabled /var/www/html
    cat > "$NGINX_CONF" <<EOF
server {
    listen ${port};
    server_name ${name};
    client_max_body_size 40m;

    location ^~ /.well-known/acme-challenge/ {
        root /var/www/html;
    }

    location /static/ {
        alias ${APP_DIR}/static/;
        expires 7d;
        access_log off;
    }

    location / {
        proxy_pass http://127.0.0.1:${BACKEND_PORT};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
        proxy_send_timeout 120s;
    }

    access_log /var/log/nginx/abi-listener.access.log;
    error_log  /var/log/nginx/abi-listener.error.log;
}
EOF
    ln -sfn "$NGINX_CONF" "$NGINX_LINK"
}

write_ssl_config() {
    local name="$1" cert="$2" key="$3"
    mkdir -p /etc/nginx/sites-available /etc/nginx/sites-enabled /var/www/html
    cat > "$NGINX_CONF" <<EOF
server {
    listen 80;
    server_name ${name};

    location ^~ /.well-known/acme-challenge/ {
        root /var/www/html;
    }
    location / {
        return 301 https://\$host\$request_uri;
    }
    access_log /var/log/nginx/abi-listener.access.log;
    error_log  /var/log/nginx/abi-listener.error.log;
}

server {
    listen 443 ssl;
    server_name ${name};
    client_max_body_size 40m;

    ssl_certificate     ${cert};
    ssl_certificate_key ${key};
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!aNULL:!MD5;
    ssl_session_cache shared:SSL:10m;
    ssl_session_timeout 1d;

    location /static/ {
        alias ${APP_DIR}/static/;
        expires 7d;
        access_log off;
    }

    location / {
        proxy_pass http://127.0.0.1:${BACKEND_PORT};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
        proxy_send_timeout 120s;
    }

    access_log /var/log/nginx/abi-listener.access.log;
    error_log  /var/log/nginx/abi-listener.error.log;
}
EOF
    ln -sfn "$NGINX_CONF" "$NGINX_LINK"
}

reload_nginx() {
    nginx -t || die "Ошибка конфигурации nginx."
    systemctl enable nginx >/dev/null 2>&1 || true
    systemctl reload nginx 2>/dev/null || systemctl restart nginx || die "Не удалось перезапустить nginx."
}

obtain_le_cert() {
    local domain="$1" email="$2"
    command -v certbot >/dev/null 2>&1 || apt_install certbot || return 1
    mkdir -p /var/www/html/.well-known/acme-challenge
    msg "Получаю сертификат Let's Encrypt для ${domain}..."
    if ! certbot certonly --webroot -w /var/www/html -d "$domain" \
        --email "$email" --agree-tos --non-interactive --keep-until-expiring \
        --deploy-hook "systemctl reload nginx"; then
        warn "Let's Encrypt не выдал сертификат. Проверьте DNS и порт 80."
        return 1
    fi
    CERT_FILE="/etc/letsencrypt/live/${domain}/fullchain.pem"
    KEY_FILE="/etc/letsencrypt/live/${domain}/privkey.pem"
    [[ -f "$CERT_FILE" && -f "$KEY_FILE" ]]
}

open_firewall() {
    local ports=(80 443)
    [[ -n "$LISTEN_PORT" && "$LISTEN_PORT" != "80" ]] && ports+=("$LISTEN_PORT")
    if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
        local p
        for p in "${ports[@]}"; do
            ufw allow "${p}/tcp" >/dev/null 2>&1 || true
        done
        ok "UFW: открыты ${ports[*]}/tcp"
    elif command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
        firewall-cmd --permanent --add-service=http >/dev/null 2>&1 || true
        firewall-cmd --permanent --add-service=https >/dev/null 2>&1 || true
        firewall-cmd --reload >/dev/null 2>&1 || true
        ok "firewalld: открыты http/https"
    fi
}

install_cli() {
    cat > /usr/local/bin/abi-listener <<'EOF'
#!/usr/bin/env bash
case "${1:-status}" in
    status)  systemctl status abi-listener --no-pager ;;
    restart) systemctl restart abi-listener && echo "abi-listener: перезапущен" ;;
    logs)    journalctl -u abi-listener -f -n 100 ;;
    *)       echo "usage: abi-listener {status|restart|logs}" ;;
esac
EOF
    chmod 755 /usr/local/bin/abi-listener
}

select_mode() {
    [[ -n "$MODE" ]] && return 0
    if [[ -n "$DOMAIN" ]]; then
        if [[ -n "$CERT_FILE" || -n "$KEY_FILE" ]]; then
            [[ -n "$CERT_FILE" && -n "$KEY_FILE" ]] || die "Нужны --cert и --key."
            MODE="domain_cert"
        elif [[ "$HTTP_ONLY" -eq 1 ]]; then
            MODE="domain_http"
        else
            if [[ -z "$EMAIL" ]]; then
                if [[ "$ASSUME_YES" -eq 1 || ! -t 0 ]]; then
                    die "Для HTTPS нужен --email (или --http)."
                fi
                ask EMAIL "Email для Let's Encrypt"
            fi
            MODE="domain_ssl"
        fi
        return 0
    fi
    if [[ -n "$IP" ]]; then
        if [[ -n "$CERT_FILE" || -n "$KEY_FILE" ]]; then
            [[ -n "$CERT_FILE" && -n "$KEY_FILE" ]] || die "Нужны --cert и --key."
            MODE="ip_cert"
        else
            MODE="ip_http"
        fi
        return 0
    fi

    need_tty
    echo
    msg "Выберите режим:"
    echo "  1) Домен + Let's Encrypt HTTPS — рекомендуется"
    echo "  2) Домен + свой сертификат"
    echo "  3) Домен + HTTP"
    echo "  4) IP + HTTP (без удалённого live-захвата)"
    echo "  5) IP + свой сертификат"
    local c=""
    read -r -p "Вариант [1]: " c || true
    c="${c:-1}"
    case "$c" in
        1) ask DOMAIN "Домен"; ask EMAIL "Email для Let's Encrypt"; MODE="domain_ssl" ;;
        2) ask DOMAIN "Домен"; ask CERT_FILE "fullchain.pem"; ask KEY_FILE "privkey.pem"; MODE="domain_cert" ;;
        3) ask DOMAIN "Домен"; MODE="domain_http" ;;
        4) IP="$(detect_ip)"; [[ -n "$IP" ]] || ask IP "IP сервера"; ask LISTEN_PORT "HTTP-порт" "80"; MODE="ip_http" ;;
        5) IP="$(detect_ip)"; [[ -n "$IP" ]] || ask IP "IP сервера"; ask CERT_FILE "fullchain.pem"; ask KEY_FILE "privkey.pem"; MODE="ip_cert" ;;
        *) die "Неверный выбор." ;;
    esac
}

validate_mode() {
    case "$MODE" in
        domain_ssl|domain_http|domain_cert)
            [[ -n "$DOMAIN" ]] || die "Не задан домен."
            DOMAIN="${DOMAIN,,}"
            DOMAIN="${DOMAIN%.}"
            valid_domain "$DOMAIN" || die "Некорректный домен: $DOMAIN"
            if [[ "$MODE" == "domain_ssl" ]]; then
                [[ -n "$EMAIL" ]] || die "Нет email."
                [[ "$EMAIL" == *@* ]] || die "Некорректный email."
            fi
            if [[ "$MODE" == "domain_cert" ]]; then
                [[ -f "$CERT_FILE" && -f "$KEY_FILE" ]] || die "Нет cert/key."
                CERT_FILE="$(readlink -f "$CERT_FILE")"
                KEY_FILE="$(readlink -f "$KEY_FILE")"
            fi
            LISTEN_PORT="80"
            ;;
        ip_http)
            [[ -n "$IP" ]] || IP="$(detect_ip)"
            valid_ip "$IP" || die "Некорректный IP: $IP"
            LISTEN_PORT="${LISTEN_PORT:-80}"
            [[ "$LISTEN_PORT" =~ ^[0-9]+$ ]] && ((LISTEN_PORT >= 1 && LISTEN_PORT <= 65535)) \
                || die "Некорректный порт."
            ;;
        ip_cert)
            [[ -n "$IP" ]] || IP="$(detect_ip)"
            valid_ip "$IP" || die "Некорректный IP: $IP"
            [[ -f "$CERT_FILE" && -f "$KEY_FILE" ]] || die "Нет cert/key."
            CERT_FILE="$(readlink -f "$CERT_FILE")"
            KEY_FILE="$(readlink -f "$KEY_FILE")"
            LISTEN_PORT="443"
            ;;
        *) die "Не выбран режим." ;;
    esac
}

confirm() {
    echo
    msg "Параметры:"
    case "$MODE" in
        domain_ssl)  echo "  домен: $DOMAIN, HTTPS Let's Encrypt, email: $EMAIL" ;;
        domain_cert) echo "  домен: $DOMAIN, свой сертификат" ;;
        domain_http) echo "  домен: $DOMAIN, HTTP" ;;
        ip_http)     echo "  IP: $IP, HTTP-порт: $LISTEN_PORT" ;;
        ip_cert)     echo "  IP: $IP, свой сертификат" ;;
    esac
    echo "  каталог: $APP_DIR"
    echo "  backend: 127.0.0.1:${BACKEND_PORT}"
    echo
    if [[ "$ASSUME_YES" -eq 0 ]]; then
        ask_yes "Продолжить?" || die "Отменено."
    fi
}

install_flow() {
    need_root
    select_mode
    validate_mode
    if [[ "$MODE" == "domain_http" || "$MODE" == "ip_http" ]]; then
        warn "Без HTTPS удалённый live-захват в браузере не работает."
    fi
    confirm
    ensure_packages
    pick_backend_port
    resolve_source 0
    msg "Копирую приложение..."
    sync_app
    setup_user
    setup_venv
    build_cache
    msg "Настраиваю systemd..."
    write_service
    restart_backend
    open_firewall

    msg "Настраиваю nginx..."
    case "$MODE" in
        domain_ssl)
            write_http_config "$DOMAIN" 80
            reload_nginx
            if obtain_le_cert "$DOMAIN" "$EMAIL"; then
                write_ssl_config "$DOMAIN" "$CERT_FILE" "$KEY_FILE"
                reload_nginx
            else
                warn "Сайт оставлен на HTTP. Проверьте DNS/порт 80 и повторите установку."
                MODE="domain_http"
            fi
            ;;
        domain_cert)
            write_ssl_config "$DOMAIN" "$CERT_FILE" "$KEY_FILE"
            reload_nginx
            ;;
        domain_http)
            write_http_config "$DOMAIN" 80
            reload_nginx
            ;;
        ip_http)
            write_http_config "$IP" "$LISTEN_PORT"
            reload_nginx
            ;;
        ip_cert)
            write_ssl_config "$IP" "$CERT_FILE" "$KEY_FILE"
            reload_nginx
            ;;
    esac

    install_cli
    local url=""
    case "$MODE" in
        domain_ssl|domain_cert) url="https://${DOMAIN}/" ;;
        domain_http) url="http://${DOMAIN}/" ;;
        ip_http) url="http://${IP}/"; [[ "$LISTEN_PORT" != "80" ]] && url="http://${IP}:${LISTEN_PORT}/" ;;
        ip_cert) url="https://${IP}/" ;;
    esac
    echo
    echo -e "${GREEN}${BOLD}✓ ABI Sound Listener установлен${RESET}"
    echo "  Сайт:    ${url}"
    echo "  Логи:    journalctl -u ${SERVICE_NAME} -f"
    echo "  Статус:  abi-listener status"
    echo "  Обновление: sudo bash ${APP_DIR}/install.sh --update --yes"
    echo
    if [[ "$MODE" == "domain_http" || "$MODE" == "ip_http" ]]; then
        echo "  ⚠ HTTPS не настроен: удалённый live-захват в браузере может не работать."
    fi
}

update_flow() {
    need_root
    [[ -f "$UNIT" ]] || die "Сайт не установлен."
    confirm
    ensure_packages
    pick_backend_port
    resolve_source 0
    msg "Обновляю приложение..."
    sync_app
    setup_user
    setup_venv
    build_cache
    write_service
    restart_backend
    install_cli
    ok "Приложение обновлено; nginx/SSL не менялись."
}

uninstall_flow() {
    need_root
    [[ -f "$UNIT" || -d "$APP_DIR" ]] || die "ABI Sound Listener не установлен."
    if [[ "$ASSUME_YES" -eq 0 ]]; then
        warn "Удалю сервис, nginx-конфиг и ${APP_DIR}. Сертификаты не удаляю."
        ask_yes "Точно удалить?" || die "Отменено."
    fi
    systemctl stop "$SERVICE_NAME" 2>/dev/null || true
    systemctl disable "$SERVICE_NAME" 2>/dev/null || true
    rm -f "$UNIT" "$NGINX_CONF" "$NGINX_LINK" /usr/local/bin/abi-listener
    systemctl daemon-reload
    if nginx -t >/dev/null 2>&1; then
        systemctl reload nginx 2>/dev/null || true
    fi
    [[ "$APP_DIR" == "/opt/abi-listener" ]] && rm -rf "$APP_DIR"
    id "$SERVICE_USER" >/dev/null 2>&1 && userdel "$SERVICE_USER" 2>/dev/null || true
    ok "Удалено."
}

status_flow() {
    local p=""
    if [[ -f "$UNIT" ]]; then
        p="$(grep -oP -- '--bind 127\.0\.0\.1:\K[0-9]+' "$UNIT" 2>/dev/null | head -n1 || true)"
        [[ -n "$p" ]] && BACKEND_PORT="$p"
    fi
    systemctl status "$SERVICE_NAME" --no-pager 2>/dev/null || true
    echo
    if curl -fsS --max-time 5 "http://127.0.0.1:${BACKEND_PORT}/api/health"; then
        echo
        ok "Backend отвечает."
    else
        warn "Backend не отвечает."
    fi
}

parse_args() {
    while (($#)); do
        case "$1" in
            --domain) DOMAIN="${2:-}"; shift 2 ;;
            --email) EMAIL="${2:-}"; shift 2 ;;
            --ip) IP="$(detect_ip)"; shift ;;
            --port) LISTEN_PORT="${2:-}"; shift 2 ;;
            --http|--no-ssl) HTTP_ONLY=1; shift ;;
            --cert) CERT_FILE="${2:-}"; shift 2 ;;
            --key) KEY_FILE="${2:-}"; shift 2 ;;
            --repo) REPO_URL="${2:-}"; shift 2 ;;
            --update) ACTION="update"; shift ;;
            --uninstall) ACTION="uninstall"; shift ;;
            --status) ACTION="status"; shift ;;
            --yes|-y) ASSUME_YES=1; shift ;;
            --help|-h) usage; exit 0 ;;
            *) die "Неизвестный параметр: $1 (--help)" ;;
        esac
    done
}

menu() {
    need_tty
    echo
    echo -e "${CYAN}${BOLD}ABI Sound Listener installer${RESET}"
    echo "  1) Установить сайт"
    echo "  2) Обновить приложение"
    echo "  3) Удалить сайт"
    echo "  4) Статус"
    echo "  5) Выход"
    local c=""
    read -r -p "Действие [1]: " c || true
    c="${c:-1}"
    case "$c" in
        1) ACTION="install" ;;
        2) ACTION="update" ;;
        3) ACTION="uninstall" ;;
        4) ACTION="status" ;;
        5) exit 0 ;;
        *) die "Неверный выбор." ;;
    esac
}

main() {
    parse_args "$@"
    [[ -n "$DOMAIN" && -n "$IP" ]] && die "Нельзя --domain и --ip одновременно."
    if [[ "$ACTION" == "install" && -z "$DOMAIN" && -z "$IP" && "$ASSUME_YES" -eq 0 ]]; then
        menu
    fi
    case "$ACTION" in
        install) install_flow ;;
        update) update_flow ;;
        uninstall) uninstall_flow ;;
        status) status_flow ;;
        *) die "Неизвестное действие." ;;
    esac
}

main "$@"
