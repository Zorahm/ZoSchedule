#!/usr/bin/env bash
# ZoSchedule: установка Telegram-бота на Linux с автозапуском (systemd).
#
#   ./install.sh                  установить или перенастроить с нуля
#   ./install.sh update           обновить с GitHub и перезапустить бота
#   ./install.sh update --force   принудительно переустановить Python-зависимости
#   ./install.sh update --deps    принудительно обновить Chromium и зависимости
#   ./install.sh deps             переустановить зависимости и Chromium
#   ./install.sh status           состояние службы
#   ./install.sh logs             журнал бота (Ctrl+C чтобы выйти)
#   ./install.sh restart          перезапустить бота (без пароля после настройки)
#   ./install.sh token            сменить токен и перезапустить
#   ./install.sh uninstall        остановить и убрать службу (файлы и .env остаются)
#
# Запускай от обычного пользователя, не от root: sudo скрипт попросит сам, только
# там, где он нужен (установка системных пакетов и настройка службы).
#
# Чат бот узнаёт из команды /go, которую пишет в группе доверенный пользователь.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_PATH="${ROOT}/$(basename "${BASH_SOURCE[0]}")"
SERVICE="zoschedule-bot"
UNIT="/etc/systemd/system/${SERVICE}.service"
SUDOERS_FILE="/etc/sudoers.d/${SERVICE}"
VENV="${ROOT}/.venv"
PY="${VENV}/bin/python"
DEPS_HASH_FILE="${VENV}/.deps.sha256"
PW_MARKER_FILE="${VENV}/.playwright-ok"
ENV_FILE="${ROOT}/.env"
CONFIG="${ROOT}/config.toml"

FORCE_DEPS=0
FORCE_PW=0
TMP_DIR=""
CURSOR_HIDDEN=0

# ----------------------------------------------------------------- UI / вывод

is_tty() { [[ -t 1 ]]; }

cleanup() {
    local code=$?
    if (( CURSOR_HIDDEN )) && is_tty; then
        printf '\033[?25h'
        CURSOR_HIDDEN=0
    fi
    if [[ -n "$TMP_DIR" && -d "$TMP_DIR" ]]; then
        rm -rf "$TMP_DIR"
    fi
    return "$code"
}
trap cleanup EXIT INT TERM

ensure_tmp_dir() {
    if [[ -z "$TMP_DIR" ]]; then
        TMP_DIR="$(mktemp -d)"
    fi
}

say() {
    if is_tty; then
        printf '\033[1;34m*\033[0m %s\n' "$*"
    else
        printf '* %s\n' "$*"
    fi
}

warn() {
    if is_tty; then
        printf '\033[1;33m!\033[0m %s\n' "$*" >&2
    else
        printf '! %s\n' "$*" >&2
    fi
}

die() {
    if is_tty; then
        printf '\033[1;31m✗\033[0m %s\n' "$*" >&2
    else
        printf '✗ %s\n' "$*" >&2
    fi
    exit 1
}

skip_step() {
    if is_tty; then
        printf '\033[2m- %s\033[0m\n' "$*"
    else
        printf -- '- %s\n' "$*"
    fi
}

done_step() {
    local label="$1" extra="${2:-}"
    if is_tty; then
        if [[ -n "$extra" ]]; then
            printf '\033[32m✓\033[0m %s \033[2m(%s)\033[0m\n' "$label" "$extra"
        else
            printf '\033[32m✓\033[0m %s\n' "$label"
        fi
    else
        if [[ -n "$extra" ]]; then
            printf '✓ %s (%s)\n' "$label" "$extra"
        else
            printf '✓ %s\n' "$label"
        fi
    fi
}

# run_step "Описание" cmd [args...]: крутит брайлевский спиннер на TTY,
# прячет вывод в лог и печатает ✓ / ✗ с последними 30 строками при ошибке.
run_step() {
    local label="$1"
    shift
    ensure_tmp_dir
    local log="${TMP_DIR}/step.$$.$RANDOM.log"
    local t0 elapsed=0

    t0="$(date +%s)"
    if is_tty; then
        local frames=('⠋' '⠙' '⠹' '⠸' '⠼' '⠴' '⠦' '⠧' '⠇' '⠏')
        local idx=0 pid rc=0
        printf '\033[?25l'
        CURSOR_HIDDEN=1
        "$@" >"$log" 2>&1 &
        pid=$!
        while kill -0 "$pid" 2>/dev/null; do
            printf '\r\033[K\033[36m%s\033[0m %s' "${frames[$idx]}" "$label"
            idx=$(( (idx + 1) % ${#frames[@]} ))
            sleep 0.08
        done
        wait "$pid" || rc=$?
        printf '\r\033[K\033[?25h'
        CURSOR_HIDDEN=0
        elapsed=$(( $(date +%s) - t0 ))
        if (( rc == 0 )); then
            done_step "$label" "${elapsed}s"
            return 0
        fi
        printf '\033[31m✗\033[0m %s \033[2m(%ss)\033[0m\n' "$label" "$elapsed" >&2
        tail -n 30 "$log" >&2 || true
        return "$rc"
    else
        local rc=0
        "$@" >"$log" 2>&1 || rc=$?
        elapsed=$(( $(date +%s) - t0 ))
        if (( rc == 0 )); then
            done_step "$label" "${elapsed}s"
            return 0
        fi
        printf '✗ %s (%ss)\n' "$label" "$elapsed" >&2
        tail -n 30 "$log" >&2 || true
        return "$rc"
    fi
}

interactive() { [[ -t 0 ]]; }

# ask "Вопрос" "значение по умолчанию": печатает ответ; без терминала отдаёт умолчание.
ask() {
    local prompt="$1" default="${2:-}" reply=""
    if ! interactive; then printf '%s' "$default"; return; fi
    read -r -p "$prompt [${default}]: " reply || true
    printf '%s' "${reply:-$default}"
}

confirm() {  # confirm "Вопрос" [y|n умолчание]
    local prompt="$1" default="${2:-y}" reply="" hint="Y/n"
    [[ "$default" == n ]] && hint="y/N"
    if ! interactive; then [[ "$default" == y ]]; return; fi
    read -r -p "$prompt [$hint]: " reply || true
    reply="${reply:-$default}"
    [[ "$reply" =~ ^[YyДд] ]]
}

sudo_cmd() {
    if [[ $EUID -eq 0 ]]; then "$@"; else sudo "$@"; fi
}

ensure_sudo_session() {
    if [[ $EUID -eq 0 ]]; then return 0; fi
    if sudo -n true 2>/dev/null; then return 0; fi
    interactive || die "Нужны права sudo, а терминала нет."
    sudo -v || die "Не удалось получить права sudo."
}

# ---------------------------------------------------------------- Python / venv

find_python() {
    local candidate
    for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1 \
            && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
            printf '%s' "$candidate"
            return 0
        fi
    done
    return 1
}

file_sha256() {
    local target="$1"
    [[ -f "$target" ]] || return 1
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$target" | awk '{print $1}'
    else
        shasum -a 256 "$target" | awk '{print $1}'
    fi
}

deps_hash() {
    local files=() f
    [[ -f "${ROOT}/backend/pyproject.toml" ]] && files+=("${ROOT}/backend/pyproject.toml")
    for f in "${ROOT}"/requirements*.txt "${ROOT}"/backend/requirements*.txt; do
        [[ -f "$f" ]] && files+=("$f")
    done
    (( ${#files[@]} )) || return 1
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "${files[@]}" | sha256sum | awk '{print $1}'
    else
        shasum -a 256 "${files[@]}" | shasum -a 256 | awk '{print $1}'
    fi
}

setup_venv() {
    local base new_hash old_hash=""
    base="$(find_python)" || die "Нужен Python 3.11 или новее. Debian/Ubuntu: sudo apt install python3 python3-venv python3-pip"

    if [[ ! -x "$PY" ]]; then
        run_step "Создаю окружение .venv ($($base --version 2>&1))" "$base" -m venv "$VENV" \
            || die "Не удалось создать venv. Debian/Ubuntu: sudo apt install python3-venv"
    fi

    new_hash="$(deps_hash || true)"
    [[ -f "$DEPS_HASH_FILE" ]] && old_hash="$(<"$DEPS_HASH_FILE")"

    if (( ! FORCE_DEPS )) && [[ -n "$new_hash" && "$new_hash" == "$old_hash" ]]; then
        skip_step "Python-зависимости актуальны"
        return 0
    fi

    run_step "Обновляю pip" "$PY" -m pip install --quiet --upgrade pip
    run_step "Устанавливаю Python-зависимости" "$PY" -m pip install --quiet -e "${ROOT}/backend"
    if [[ -n "$new_hash" ]]; then
        printf '%s\n' "$new_hash" >"$DEPS_HASH_FILE"
    fi
}

playwright_version() {
    "$PY" - <<'PY' 2>/dev/null || true
import importlib.metadata
print(importlib.metadata.version("playwright"))
PY
}

playwright_chromium_ready() {
    "$PY" - <<'PY' 2>/dev/null
from pathlib import Path
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    exe = Path(p.chromium.executable_path)
    raise SystemExit(0 if exe.is_file() else 1)
PY
}

setup_browser() {
    local pw_ver old_ver=""
    pw_ver="$(playwright_version)"
    [[ -f "$PW_MARKER_FILE" ]] && old_ver="$(<"$PW_MARKER_FILE")"

    if (( ! FORCE_PW )) && [[ -n "$pw_ver" && "$pw_ver" == "$old_ver" ]] && playwright_chromium_ready; then
        skip_step "Браузер Chromium актуален (playwright ${pw_ver})"
        return 0
    fi

    ensure_sudo_session
    if run_step "Устанавливаю Chromium и системные библиотеки" "$PY" -m playwright install --with-deps chromium; then
        [[ -n "$pw_ver" ]] && printf '%s\n' "$pw_ver" >"$PW_MARKER_FILE"
        return 0
    fi

    warn "Системные библиотеки через apt не поставились, пробую поставить только Chromium"
    run_step "Устанавливаю Chromium (без системных пакетов)" "$PY" -m playwright install chromium \
        || die "Не удалось поставить Chromium."
    [[ -n "$pw_ver" ]] && printf '%s\n' "$pw_ver" >"$PW_MARKER_FILE"
}

# ------------------------------------------------------------------ .env / config

# set_env_key KEY VALUE: пишет строку в .env, чужие строки не трогает.
set_env_key() {
    KEY="$1" VALUE="$2" FILE="$ENV_FILE" "$PY" - <<'PY'
import os, pathlib, re

key, value, path = os.environ["KEY"], os.environ["VALUE"], pathlib.Path(os.environ["FILE"])
lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
out, done = [], False
for line in lines:
    if re.match(rf"^\s*(export\s+)?{re.escape(key)}\s*=", line):
        if not done:
            out.append(f"{key}={value}")
            done = True
        continue
    out.append(line)
if not done:
    out.append(f"{key}={value}")
path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
    chmod 600 "$ENV_FILE"
}

# env_get KEY: значение из .env (пусто, если строки нет).
env_get() {
    [[ -f "$ENV_FILE" ]] || return 0
    { grep -E "^[[:space:]]*(export[[:space:]]+)?$1=" "$ENV_FILE" || true; } | tail -n 1 | cut -d= -f2-
}

env_has_token() {
    [[ -f "$ENV_FILE" ]] && grep -Eq '^[[:space:]]*(export[[:space:]]+)?ZOSCHEDULE_BOT_TOKEN=.+' "$ENV_FILE"
}

# check_token TOKEN: печатает @имя бота, код 1 если Telegram токен не принял.
check_token() {
    ZS_TOKEN="$1" "$PY" - <<'PY'
import json, os, sys, urllib.request

try:
    url = "https://api.telegram.org/bot" + os.environ["ZS_TOKEN"] + "/getMe"
    data = json.load(urllib.request.urlopen(url, timeout=20))
except Exception:
    sys.exit(1)
if not data.get("ok"):
    sys.exit(1)
print(data["result"]["username"])
PY
}

ask_token() {
    local token name tries=0
    interactive || die "Токен не задан, а терминала нет. Задай ZOSCHEDULE_BOT_TOKEN в ${ENV_FILE}."
    while (( tries < 3 )); do
        tries=$((tries + 1))
        read -r -s -p "Токен бота (выдаёт @BotFather, ввод скрыт): " token || true
        echo
        [[ -n "$token" ]] || { warn "Пустой ввод."; continue; }
        if name="$(check_token "$token")"; then
            done_step "Бот найден: @${name}"
            set_env_key ZOSCHEDULE_BOT_TOKEN "$token"
            return 0
        fi
        warn "Telegram не принял этот токен (или нет интернета)."
        if confirm "Сохранить его всё равно?" n; then
            set_env_key ZOSCHEDULE_BOT_TOKEN "$token"
            return 0
        fi
    done
    die "Токен не введён."
}

# cfg_get SECTION KEY: значение из config.toml.
cfg_get() {
    "$PY" - "$1" "$2" "$CONFIG" <<'PY'
import sys, tomllib

section, key, path = sys.argv[1:4]
with open(path, "rb") as handle:
    print(tomllib.load(handle).get(section, {}).get(key, ""))
PY
}

# cfg_set SECTION KEY VALUE: меняет строковое значение, комментарий в строке сохраняет.
cfg_set() {
    SECTION="$1" KEY="$2" VALUE="$3" FILE="$CONFIG" "$PY" - <<'PY'
import os, pathlib, re

section, key, value = os.environ["SECTION"], os.environ["KEY"], os.environ["VALUE"]
path = pathlib.Path(os.environ["FILE"])
text = path.read_text(encoding="utf-8")
block = re.search(rf"(?ms)^\[{re.escape(section)}\][ \t]*$.*?(?=^\[|\Z)", text)
if block is None:
    raise SystemExit(f"в config.toml нет раздела [{section}]")
line = re.compile(rf'(?m)^({re.escape(key)}\s*=\s*)"[^"]*"')
if not line.search(block.group(0)):
    raise SystemExit(f"в разделе [{section}] нет строки {key} = \"...\"")
updated = line.sub(lambda m: f'{m.group(1)}"{value}"', block.group(0), count=1)
path.write_text(text[: block.start()] + updated + text[block.end():], encoding="utf-8")
PY
}

valid_time() { [[ "$1" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]]; }

configure() {
    if env_has_token; then
        if confirm "Токен бота уже сохранён в .env. Оставить?" y; then
            skip_step "Токен оставлен прежним"
        else
            ask_token
        fi
    else
        ask_token
    fi

    say "Настройки (Enter оставит текущее значение)"
    local group today week
    group="$(ask "Группа (ровно как на сайте колледжа)" "$(cfg_get group name)")"
    if [[ -n "$group" && "$group" != *'"'* && "$group" != *'\'* ]]; then
        cfg_set group name "$group"
    else
        warn "Название группы не подошло, оставляю прежнее."
    fi

    local trusted
    trusted="$(ask "Telegram-id доверенных через запятую (свой id покажет @userinfobot)" "$(env_get ZOSCHEDULE_BOT_TRUSTED_USERS)")"
    trusted="${trusted// /}"
    if [[ "$trusted" =~ ^[0-9]+(,[0-9]+)*$ ]]; then
        set_env_key ZOSCHEDULE_BOT_TRUSTED_USERS "$trusted"
    else
        warn "Доверенные не заданы (нужны числа через запятую): /go не примет никто. Впиши ZOSCHEDULE_BOT_TRUSTED_USERS в ${ENV_FILE}."
    fi

    today="$(ask "Время картинки «Сегодня», МСК" "$(cfg_get bot today_at)")"
    if valid_time "$today"; then cfg_set bot today_at "$today"; else warn "Время «Сегодня» не в формате ЧЧ:ММ, оставляю прежнее."; fi

    week="$(ask "Время недельного расписания по воскресеньям, МСК" "$(cfg_get bot week_at)")"
    if valid_time "$week"; then cfg_set bot week_at "$week"; else warn "Время недели не в формате ЧЧ:ММ, оставляю прежнее."; fi
}

# ------------------------------------------------------------------------ systemd / sudoers

have_systemd() {
    command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]
}

can_manage_service_nopass() {
    [[ $EUID -eq 0 ]] && return 0
    sudo -n systemctl is-active "$SERVICE" >/dev/null 2>&1 && return 0
    sudo -n systemctl status "$SERVICE" >/dev/null 2>&1 && return 0
    [[ -f "$SUDOERS_FILE" ]]
}

ensure_sudoers() {
    have_systemd || return 0
    [[ $EUID -eq 0 ]] && return 0
    if can_manage_service_nopass; then
        return 0
    fi

    local user sysctl tmp
    user="$(id -un)"
    sysctl="$(command -v systemctl)"
    ensure_tmp_dir
    tmp="${TMP_DIR}/sudoers.${SERVICE}"
    cat >"$tmp" <<EOF
${user} ALL=(root) NOPASSWD: ${sysctl} restart ${SERVICE}, ${sysctl} start ${SERVICE}, ${sysctl} stop ${SERVICE}, ${sysctl} is-active ${SERVICE}, ${sysctl} status ${SERVICE}
EOF
    if command -v visudo >/dev/null 2>&1; then
        visudo -cf "$tmp" >/dev/null || die "Невалидное правило sudoers для ${SERVICE}"
    fi
    ensure_sudo_session
    run_step "Настраиваю sudo без пароля для службы ${SERVICE}" sudo_cmd install -m 0440 "$tmp" "$SUDOERS_FILE"
}

write_unit() {
    local user tmp
    user="$(id -un)"
    ensure_tmp_dir
    tmp="${TMP_DIR}/${SERVICE}.service"
    cat >"$tmp" <<EOF
[Unit]
Description=ZoSchedule Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${user}
WorkingDirectory=${ROOT}/backend
Environment=PYTHONUNBUFFERED=1
ExecStart=${PY} -m app.bot run
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
    sudo_cmd install -m 644 "$tmp" "$UNIT"
}

svc_restart() {
    if [[ $EUID -eq 0 ]]; then
        systemctl restart "$SERVICE"
    elif sudo -n systemctl restart "$SERVICE" 2>/dev/null; then
        return 0
    else
        ensure_sudo_session
        sudo systemctl restart "$SERVICE"
    fi
}

svc_is_active() {
    if [[ $EUID -eq 0 ]]; then
        systemctl is-active --quiet "$SERVICE"
    elif sudo -n systemctl is-active --quiet "$SERVICE" 2>/dev/null; then
        return 0
    else
        sudo systemctl is-active --quiet "$SERVICE"
    fi
}

install_service() {
    if ! have_systemd; then
        warn "systemd не найден: автозапуск не настроен."
        say "Запуск вручную: cd ${ROOT}/backend && ${PY} -m app.bot run"
        return 0
    fi
    ensure_sudo_session
    write_unit
    ensure_sudoers
    run_step "Включаю и запускаю службу ${SERVICE}" bash -c '
        if [[ $EUID -eq 0 ]]; then
            systemctl daemon-reload && systemctl enable "$1" >/dev/null && systemctl restart "$1"
        else
            sudo systemctl daemon-reload && sudo systemctl enable "$1" >/dev/null && sudo systemctl restart "$1"
        fi
    ' _ "$SERVICE"
    sleep 2
    if svc_is_active; then
        done_step "Бот запущен и добавлен в автозапуск"
    else
        warn "Служба не поднялась. Последние записи журнала:"
        sudo_cmd journalctl -u "$SERVICE" -n 25 --no-pager || true
        exit 1
    fi
}

# ------------------------------------------------------------------------ commands

plural_files() {
    local n="$1" m10 m100
    m10=$(( n % 10 ))
    m100=$(( n % 100 ))
    if (( m10 == 1 && m100 != 11 )); then printf 'файл'
    elif (( m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) )); then printf 'файла'
    else printf 'файлов'
    fi
}

pull_code() {
    local old_sha new_sha count script_before script_after changed
    if [[ "${ZOSCHEDULE_SKIP_PULL:-0}" == "1" ]]; then
        old_sha="${ZOSCHEDULE_OLD_SHA:-}"
        new_sha="$(git -C "$ROOT" rev-parse --short HEAD)"
        if [[ -n "$old_sha" && "$old_sha" != "$new_sha" ]]; then
            skip_step "Код уже обновлён (${old_sha} -> ${new_sha})"
        else
            skip_step "Обновление кода пропущено (${new_sha})"
        fi
        return 0
    fi

    old_sha="$(git -C "$ROOT" rev-parse --short HEAD)"
    script_before="$(file_sha256 "$SCRIPT_PATH" || true)"

    if ! run_step "Проверяю обновления на GitHub" git -C "$ROOT" -c core.fileMode=false pull --ff-only; then
        changed="$(git -C "$ROOT" -c core.fileMode=false diff --name-only || true)"
        if [[ -n "$changed" ]]; then
            warn "Мешают локальные правки в отслеживаемых файлах:"
            printf '%s\n' "$changed" | sed 's/^/  /' >&2
            warn "Если они не нужны, сбрось командой: git checkout -- <файл>"
        fi
        die "Не удалось обновить код с GitHub."
    fi

    new_sha="$(git -C "$ROOT" rev-parse --short HEAD)"
    if [[ "$old_sha" == "$new_sha" ]]; then
        skip_step "Код уже актуальный (${new_sha})"
        return 0
    fi

    count="$(git -C "$ROOT" diff --name-only "$old_sha" "$new_sha" | wc -l | tr -d ' ')"
    done_step "Код обновлён  ${old_sha} -> ${new_sha}" "${count} $(plural_files "$count")"

    script_after="$(file_sha256 "$SCRIPT_PATH" || true)"
    if [[ -z "${ZOSCHEDULE_REEXEC:-}" && -n "$script_before" && -n "$script_after" && "$script_before" != "$script_after" ]]; then
        chmod +x "$SCRIPT_PATH" 2>/dev/null || true
        done_step "install.sh обновился, продолжаю новой версией"
        cleanup
        exec env ZOSCHEDULE_REEXEC=1 ZOSCHEDULE_SKIP_PULL=1 ZOSCHEDULE_OLD_SHA="$old_sha" "$SCRIPT_PATH" update "$@"
    fi
}

parse_flags() {
    local arg
    for arg in "$@"; do
        case "$arg" in
            --force) FORCE_DEPS=1 ;;
            --deps)  FORCE_PW=1 ;;
            *) die "Неизвестный флаг: ${arg} (см. ./install.sh help)" ;;
        esac
    done
}

cmd_install() {
    parse_flags "$@"
    [[ "$(uname -s)" == Linux ]] || die "Этот скрипт для Linux. На Windows используй start-bot.bat"
    if [[ $EUID -eq 0 && -z "${ALLOW_ROOT:-}" ]]; then
        die "Запусти от обычного пользователя (sudo скрипт попросит сам). Осознанно от root: ALLOW_ROOT=1 ./install.sh"
    fi
    [[ -f "${ROOT}/backend/pyproject.toml" ]] || die "Запускай скрипт из корня проекта ZoSchedule."

    setup_venv
    setup_browser
    configure
    install_service

    cat <<EOF

Готово. Осталось два шага в Telegram:
  1. Добавь бота в группу (это должен сделать доверенный человек, иначе бот сразу
     выйдет) и дай права администратора на удаление и закрепление сообщений.
  2. Доверенный пользователь пишет в группе (в нужной теме, если группа с темами)
     команду /go.

Полезные команды:
  ./install.sh update      обновить с GitHub и перезапустить
  ./install.sh status      состояние службы
  ./install.sh logs        журнал работы
  ./install.sh restart     перезапуск без пароля
EOF
}

cmd_update() {
    parse_flags "$@"
    [[ "$(uname -s)" == Linux ]] || die "Этот скрипт для Linux. На Windows используй start-bot.bat"
    command -v git >/dev/null 2>&1 || die "Нужен git."
    git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1 \
        || die "Каталог ${ROOT} не является git-репозиторием."

    pull_code "$@"
    setup_venv
    setup_browser

    if have_systemd; then
        ensure_sudoers
        run_step "Перезапускаю службу ${SERVICE}" svc_restart
        sleep 2
        if svc_is_active; then
            done_step "Бот обновлён и работает"
        else
            warn "Служба не поднялась после обновления. Последние записи журнала:"
            sudo_cmd journalctl -u "$SERVICE" -n 25 --no-pager || true
            exit 1
        fi
    else
        warn "systemd не найден: перезапусти бота вручную."
    fi
}

cmd_deps() {
    FORCE_DEPS=1
    FORCE_PW=1
    [[ "$(uname -s)" == Linux ]] || die "Этот скрипт для Linux. На Windows используй start-bot.bat"
    setup_venv
    setup_browser
}

cmd_restart() {
    have_systemd || die "systemd не найден."
    ensure_sudoers
    run_step "Перезапускаю службу ${SERVICE}" svc_restart
    sleep 1
    if svc_is_active; then
        done_step "Служба ${SERVICE} перезапущена"
    else
        warn "Служба не поднялась. Последние записи журнала:"
        sudo_cmd journalctl -u "$SERVICE" -n 25 --no-pager || true
        exit 1
    fi
}

cmd_token() {
    setup_venv_quiet
    ask_token
    if have_systemd; then
        ensure_sudoers
        run_step "Перезапускаю службу ${SERVICE}" svc_restart
    fi
}

setup_venv_quiet() {
    [[ -x "$PY" ]] || die "Сначала выполни ./install.sh"
}

cmd_uninstall() {
    have_systemd || die "systemd не найден: удалять нечего."
    ensure_sudo_session
    run_step "Останавливаю и убираю службу ${SERVICE}" bash -c '
        if [[ $EUID -eq 0 ]]; then
            systemctl disable --now "$1" 2>/dev/null || true
            rm -f "$2" "$3"
            systemctl daemon-reload
        else
            sudo systemctl disable --now "$1" 2>/dev/null || true
            sudo rm -f "$2" "$3"
            sudo systemctl daemon-reload
        fi
    ' _ "$SERVICE" "$UNIT" "$SUDOERS_FILE"
    say "Готово. Каталог ${ROOT}, .env и .venv не тронуты: удали их вручную, если нужно."
}

main() {
    local cmd="${1:-install}"
    [[ $# -gt 0 ]] && shift
    case "$cmd" in
        install)   cmd_install "$@" ;;
        update)    cmd_update "$@" ;;
        deps)      cmd_deps ;;
        status)    sudo_cmd systemctl status "$SERVICE" --no-pager || true ;;
        logs)      sudo_cmd journalctl -u "$SERVICE" -f -n 100 ;;
        restart)   cmd_restart ;;
        token)     cmd_token ;;
        uninstall) cmd_uninstall ;;
        -h|--help|help) sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' ;;
        *) die "Неизвестная команда: ${cmd} (см. ./install.sh help)" ;;
    esac
}

# Выполняем только при прямом запуске: так функции можно подключить и проверить отдельно.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
