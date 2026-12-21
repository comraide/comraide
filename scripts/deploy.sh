#!/usr/bin/env bash
set -euo pipefail

APP_IMAGE=${APP_IMAGE:-ghcr.io/comraide/comraide:latest}
export APP_IMAGE
COMPOSE_URL=${COMPOSE_URL:-https://raw.githubusercontent.com/comraide/comraide/master/compose.yaml}
compose_profile_args=(--profile tls)
database_mode=compose
external_database_url=

fail() {
    printf 'Error: %s\n' "$*" >&2
    exit 1
}

info() {
    printf '%s\n' "$*"
}

compose() {
    docker compose "${compose_profile_args[@]}" "$@"
}

random_token() {
    local length=$1
    local output=
    local piece

    while ((${#output} < length)); do
        piece=$(cat /proc/sys/kernel/random/uuid)
        output+=${piece//-/}
    done
    printf '%s' "${output:0:length}"
}

dotenv_quote() {
    local value=$1
    value=${value//\\/\\\\}
    value=${value//\"/\\\"}
    printf '"%s"' "$value"
}

prompt_value() {
    local prompt_text=$1
    local default=${2-}
    local reply

    if [[ -n $default ]]; then
        printf '%s [%s]: ' "$prompt_text" "$default" >&2
    else
        printf '%s: ' "$prompt_text" >&2
    fi
    IFS= read -r reply <&9 || fail "input ended while reading $prompt_text"
    printf '%s' "${reply:-$default}"
}

prompt_secret() {
    local prompt_text=$1
    local reply

    printf '%s: ' "$prompt_text" >&2
    IFS= read -r -s reply <&9 || fail "input ended while reading $prompt_text"
    printf '\n' >&2
    printf '%s' "$reply"
}

prompt_yes_no() {
    local prompt_text=$1
    local default=$2
    local suffix reply normalized

    if [[ $default == yes ]]; then
        suffix='[Y/n]'
    else
        suffix='[y/N]'
    fi

    while true; do
        printf '%s %s: ' "$prompt_text" "$suffix" >&2
        IFS= read -r reply <&9 || fail "input ended while reading $prompt_text"
        normalized=${reply,,}
        if [[ -z $normalized ]]; then
            if [[ $default == yes ]]; then
                return 0
            fi
            return 1
        fi
        case $normalized in
            y|yes) return 0 ;;
            n|no) return 1 ;;
        esac
        printf 'Answer y or n.\n' >&2
    done
}

require_nonempty() {
    local value=$1
    local name=$2
    [[ -n $value ]] || fail "$name must not be empty"
}

validate_database_url() {
    local value=$1
    [[ $value == postgresql+psycopg://* ]] || fail 'PostgreSQL connection string must start with postgresql+psycopg://'
}

validate_domain() {
    local value=$1
    local label='[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    ((${#value} <= 253)) || fail 'ADMIN_WEB_DOMAIN is too long'
    [[ $value == *.* ]] || fail 'ADMIN_WEB_DOMAIN must be a public DNS name, not a plain local hostname'
    [[ $value =~ ^${label}(\.${label})*$ ]] || fail 'ADMIN_WEB_DOMAIN must be a DNS hostname without scheme or path'
}

validate_email() {
    local value=$1
    [[ $value =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] || fail 'TRAEFIK_ACME_EMAIL must be an email address'
}

validate_allowed_user_ids() {
    local value=$1
    [[ $value =~ ^([0-9]+(,[0-9]+)*)?$ ]] || fail 'ALLOWED_USER_IDS must be empty or comma-separated numeric IDs'
}

validate_not_placeholder() {
    local value=$1
    local name=$2
    case $value in
        replace-with-*|change-me) fail "$name still contains the example placeholder" ;;
    esac
}

env_value() {
    local key=$1
    local line value

    line=$(grep -E "^${key}=" .env | tail -n 1 || true)
    [[ -n $line ]] || return 1
    value=${line#*=}
    value=${value%$'\r'}
    if [[ $value == \"*\" && $value == *\" && ${#value} -ge 2 ]]; then
        value=${value:1:${#value}-2}
        value=${value//\\\"/\"}
        value=${value//\\\\/\\}
    elif [[ $value == \'*\' && $value == *\' && ${#value} -ge 2 ]]; then
        value=${value:1:${#value}-2}
    fi
    printf '%s' "$value"
}

require_env_value() {
    local key=$1
    local value

    value=$(env_value "$key") || fail ".env does not contain $key; choose overwrite or fix it manually"
    require_nonempty "$value" "$key"
    printf '%s' "$value"
}

download_compose() {
    local temporary

    if [[ -f compose.yaml ]]; then
        cp -p compose.yaml compose.yaml.backup
        info 'Replacing existing compose.yaml; previous copy is compose.yaml.backup.'
    fi

    info 'Downloading compose.yaml.'
    temporary=$(mktemp compose.yaml.download.XXXXXX)
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$COMPOSE_URL" -o "$temporary" || fail 'could not download compose.yaml'
    elif command -v wget >/dev/null 2>&1; then
        wget -q "$COMPOSE_URL" -O "$temporary" || fail 'could not download compose.yaml'
    else
        fail 'curl or wget is required to download compose.yaml'
    fi
    mv "$temporary" compose.yaml
}

write_env_file() {
    local telegram_bot_token=$1
    local telegram_oidc_client_secret=$2
    local allowed_user_ids=$3
    local database_url=$4
    local postgres_password=$5
    local timezone=$6
    local openai_base_url=$7
    local openai_api_key=$8
    local openai_model=$9
    local openai_structured_output=${10}
    local web_session_secret=${11}
    local web_domain=${12}
    local traefik_acme_email=${13}
    local compose_profiles=${14}
    local user_web_domain=${15}
    local temporary

    temporary=$(mktemp .env.write.XXXXXX)
    (
        umask 077
        {
            printf 'TELEGRAM_BOT_TOKEN=%s\n' "$(dotenv_quote "$telegram_bot_token")"
            printf 'TELEGRAM_OIDC_CLIENT_SECRET=%s\n' "$(dotenv_quote "$telegram_oidc_client_secret")"
            printf 'ALLOWED_USER_IDS=%s\n' "$(dotenv_quote "$allowed_user_ids")"
            if [[ -n $database_url ]]; then
                printf 'DATABASE_URL=%s\n' "$(dotenv_quote "$database_url")"
            fi
            printf 'POSTGRES_PASSWORD=%s\n' "$(dotenv_quote "$postgres_password")"
            printf 'TIMEZONE=%s\n' "$(dotenv_quote "$timezone")"
            printf 'OPENAI_BASE_URL=%s\n' "$(dotenv_quote "$openai_base_url")"
            printf 'OPENAI_API_KEY=%s\n' "$(dotenv_quote "$openai_api_key")"
            printf 'OPENAI_MODEL=%s\n' "$(dotenv_quote "$openai_model")"
            printf 'OPENAI_STRUCTURED_OUTPUT=%s\n' "$openai_structured_output"
            printf 'OPENAI_TIMEOUT_SECONDS=20\n'
            printf 'OPENAI_MAX_OUTPUT_TOKENS=800\n'
            printf 'EXTRACTION_MAX_RETRIES=2\n'
            printf 'EXTRACTION_BACKOFF_SECONDS=0.5\n'
            printf 'POLLING_TIMEOUT_SECONDS=30\n'
            printf 'POLLING_ERROR_BACKOFF_SECONDS=2\n'
            printf 'MAX_REPLY_CHARS=3500\n'
            printf 'LOG_LEVEL=INFO\n'
            printf 'WEB_SESSION_SECRET=%s\n' "$(dotenv_quote "$web_session_secret")"
            printf 'WEB_COOKIE_SECURE=true\n'
            printf 'ADMIN_WEB_DOMAIN=%s\n' "$(dotenv_quote "$web_domain")"
            printf 'USER_WEB_DOMAIN=%s\n' "$(dotenv_quote "$user_web_domain")"
            printf 'TRAEFIK_ACME_EMAIL=%s\n' "$(dotenv_quote "$traefik_acme_email")"
            printf 'COMPOSE_PROFILES=%s\n' "$compose_profiles"
            printf 'APP_IMAGE=%s\n' "$(dotenv_quote "$APP_IMAGE")"
        } > "$temporary"
    )
    mv "$temporary" .env
    chmod 600 .env
}

collect_new_env() {
    local database_mode=$1
    local external_database_url=${2-}
    local telegram_bot_token telegram_oidc_client_secret allowed_user_ids postgres_password database_url timezone
    local openai_base_url openai_api_key openai_model structured_output
    local web_session_secret web_domain user_web_domain traefik_acme_email compose_profiles

    telegram_bot_token=$(prompt_secret 'Telegram bot token')
    require_nonempty "$telegram_bot_token" 'Telegram bot token'
    validate_not_placeholder "$telegram_bot_token" 'TELEGRAM_BOT_TOKEN'

    telegram_oidc_client_secret=$(prompt_secret 'OpenID Connect client secret from @BotFather Login Widget')
    require_nonempty "$telegram_oidc_client_secret" 'OpenID Connect client secret'
    validate_not_placeholder "$telegram_oidc_client_secret" 'TELEGRAM_OIDC_CLIENT_SECRET'

    allowed_user_ids=$(prompt_value 'Allowed numeric Telegram user IDs, comma-separated; empty allows everyone' '')
    validate_allowed_user_ids "$allowed_user_ids"

    if [[ $database_mode == compose ]]; then
        compose_profiles=compose-db,tls
        database_url=
        postgres_password=$(prompt_secret 'PostgreSQL password using letters and digits; leave empty to generate one')
        if [[ -z $postgres_password ]]; then
            postgres_password=$(random_token 40)
            info 'Generated a random PostgreSQL password.'
        fi
        [[ $postgres_password =~ ^[A-Za-z0-9]{12,}$ ]] || fail 'POSTGRES_PASSWORD must contain at least 12 letters or digits'
    else
        compose_profiles=tls
        postgres_password=$(random_token 40)
        database_url=$external_database_url
    fi

    timezone=$(prompt_value 'IANA timezone' 'UTC')
    require_nonempty "$timezone" 'TIMEZONE'

    openai_base_url=$(prompt_value 'OpenAI-compatible base URL' 'https://api.openai.com/v1')
    [[ $openai_base_url == http://* || $openai_base_url == https://* ]] || fail 'OPENAI_BASE_URL must start with http:// or https://'

    openai_api_key=$(prompt_secret 'OpenAI-compatible API key')
    require_nonempty "$openai_api_key" 'OpenAI API key'

    openai_model=$(prompt_value 'Model name' '')
    require_nonempty "$openai_model" 'OPENAI_MODEL'

    if prompt_yes_no 'Does the endpoint support structured output schema constraints' yes; then
        structured_output=true
    else
        structured_output=false
    fi

    web_domain=$(prompt_value 'Public admin interface DNS name' '')
    validate_domain "$web_domain"

    user_web_domain=$(prompt_value 'Public user interface DNS name' '')
    validate_domain "$user_web_domain"

    traefik_acme_email=$(prompt_value "Let's Encrypt contact email" '')
    validate_email "$traefik_acme_email"

    web_session_secret=$(random_token 64)
    write_env_file \
        "$telegram_bot_token" \
        "$telegram_oidc_client_secret" \
        "$allowed_user_ids" \
        "$database_url" \
        "$postgres_password" \
        "$timezone" \
        "$openai_base_url" \
        "$openai_api_key" \
        "$openai_model" \
        "$structured_output" \
        "$web_session_secret" \
        "$web_domain" \
        "$traefik_acme_email" \
        "$compose_profiles" \
        "$user_web_domain"
}

validate_existing_env() {
    local database_mode=$1
    local key value

    for key in \
        TELEGRAM_BOT_TOKEN \
        TELEGRAM_OIDC_CLIENT_SECRET \
        TIMEZONE \
        OPENAI_BASE_URL \
        OPENAI_API_KEY \
        OPENAI_MODEL \
        WEB_SESSION_SECRET \
        ADMIN_WEB_DOMAIN \
        USER_WEB_DOMAIN \
        TRAEFIK_ACME_EMAIL; do
        value=$(require_env_value "$key")
        validate_not_placeholder "$value" "$key"
    done

    validate_domain "$(require_env_value ADMIN_WEB_DOMAIN)"
    validate_domain "$(require_env_value USER_WEB_DOMAIN)"
    validate_email "$(require_env_value TRAEFIK_ACME_EMAIL)"

    value=$(env_value WEB_COOKIE_SECURE || true)
    [[ ${value,,} == true ]] || fail 'WEB_COOKIE_SECURE=true is required for the Traefik HTTPS deployment'

    if [[ $database_mode == compose ]]; then
        value=$(require_env_value POSTGRES_PASSWORD)
        validate_not_placeholder "$value" 'POSTGRES_PASSWORD'
        [[ $value =~ ^[A-Za-z0-9]{12,}$ ]] || fail 'POSTGRES_PASSWORD must contain at least 12 letters or digits'
    else
        validate_database_url "$(require_env_value DATABASE_URL)"
    fi
}

ask_database_mode() {
    if prompt_yes_no 'Start PostgreSQL with Docker Compose' yes; then
        database_mode=compose
        compose_profile_args+=(--profile compose-db)
    else
        database_mode=external
        external_database_url=$(prompt_secret 'External PostgreSQL connection string')
        validate_database_url "$external_database_url"
    fi
}

use_existing_env() {
    database_mode=$(derive_database_mode_from_env)
    if [[ $database_mode == compose ]]; then
        compose_profile_args+=(--profile compose-db)
    else
        prepare_external_mode_from_env
    fi
    validate_existing_env "$database_mode"
    info 'Using existing .env.'
}

derive_database_mode_from_env() {
    local profiles

    profiles=$(env_value COMPOSE_PROFILES || true)
    case ",${profiles}," in
        *,compose-db,*)
            printf 'compose'
            ;;
        *)
            printf 'external'
            ;;
    esac
}

prepare_external_mode_from_env() {
    if [[ -z $(env_value POSTGRES_PASSWORD || true) ]]; then
        POSTGRES_PASSWORD=$(random_token 40)
        export POSTGRES_PASSWORD
    fi
}

app_is_running() {
    local services

    services=$(compose ps --status running --services 2>/dev/null || true)
    grep -Eq '^(bot|web)$' <<< "$services"
}

main() {
    unset DATABASE_URL
    unset POSTGRES_PASSWORD
    local overwrite_choice env_backup was_running=false compose_version
    local assume_yes=false argument

    for argument in "$@"; do
        case $argument in
            -y|--yes)
                assume_yes=true
                ;;
            *)
                fail "unknown argument: $argument (usage: deploy.sh [-y|--yes])"
                ;;
        esac
    done

    tty_readable=false
    if (true < /dev/tty) 2>/dev/null; then
        tty_readable=true
    fi
    if [[ -z ${COMRAIDE_DEPLOY_FORCE_STDIN:-} ]] && [[ ! -t 0 ]] && [[ $tty_readable == true ]]; then
        exec 9< /dev/tty
    else
        exec 9<&0
    fi

    command -v docker >/dev/null 2>&1 || fail 'docker is required'
    docker compose version >/dev/null 2>&1 || fail 'Docker Compose v2 is required'
    compose_version=$(docker compose version --short 2>/dev/null || true)
    compose_version=${compose_version#v}
    require_nonempty "$compose_version" 'detected Docker Compose version'
    if [[ $(printf '%s\n2.20.2\n' "$compose_version" | sort -V | head -n1) != 2.20.2 ]]; then
        fail "Docker Compose v2.20.2 or newer is required, found v$compose_version"
    fi
    download_compose

    if [[ -f .env ]]; then
        if [[ $assume_yes == true ]]; then
            use_existing_env
        else
            while true; do
                printf 'Existing .env found. Use it or overwrite it? [u/o]: '
                IFS= read -r overwrite_choice <&9 || fail 'input ended while reading the .env choice'
                case ${overwrite_choice,,} in
                    ''|u|use)
                        use_existing_env
                        break
                        ;;
                    o|overwrite)
                        env_backup=.env.backup.$(date +%Y%m%d%H%M%S).$$
                        cp -p .env "$env_backup"
                        chmod 600 "$env_backup"
                        ask_database_mode
                        collect_new_env "$database_mode" "$external_database_url"
                        info "Wrote a new .env; previous copy is $env_backup."
                        break
                        ;;
                esac
                printf 'Answer u or o.\n'
            done
        fi
    else
        if [[ $assume_yes == true ]]; then
            printf 'Warning: --yes was passed but no .env file exists; creating one interactively.\n' >&2
        fi
        ask_database_mode
        collect_new_env "$database_mode" "$external_database_url"
        info 'Wrote a new .env.'
    fi

    compose config --quiet

    if app_is_running; then
        was_running=true
        info 'Running application containers detected; upgrading after migrations.'
    else
        info 'No running application containers detected; performing a fresh start.'
    fi

    info "Pulling $APP_IMAGE."
    docker pull "$APP_IMAGE"
    compose pull traefik >/dev/null
    if [[ $database_mode == compose ]]; then
        compose pull db >/dev/null
    fi

    info 'Applying database migrations.'
    if [[ $database_mode == compose ]]; then
        compose run --rm migrate
    else
        compose run --rm --no-deps migrate
    fi

    if [[ $was_running == true ]]; then
        info 'Restarting the application with the new image.'
        compose up --detach --no-build --no-deps --force-recreate bot web userweb
    else
        info 'Starting the application.'
        compose up --detach --no-build --no-deps bot web userweb
    fi
    compose up --detach --no-build traefik

    info 'Deployment completed.'
    info 'User sign-in requires one-time setup in the @BotFather mini app: select the'
    info 'bot, open Login Widget and use "Switch to OpenID Connect Login" if not done yet.'
    info 'Register the interface origin (https://<user-domain>) and its callback'
    info '(https://<user-domain>/api/auth/telegram/callback) as Allowed URLs there.'
    info 'The client secret shown there is the TELEGRAM_OIDC_CLIENT_SECRET this installer asked for.'
    compose ps
}

main "$@"
