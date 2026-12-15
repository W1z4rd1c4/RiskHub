#!/bin/sh
# The official nginx entrypoint runs this as the same unprivileged user as nginx.
set -eu
export LC_ALL=C

validate_name() {
    case "$1" in
        ''|.*|*..*|*[!A-Za-z0-9.:-]*)
            echo "Expected an explicit RiskHub hostname or IP address." >&2
            exit 1 ;;
        *:*)
            case "$1" in
                *[!A-Fa-f0-9:]*)
                    echo "Set the RiskHub hostname without a port." >&2
                    exit 1 ;;
                *:*:*) printf '[%s]' "$1" ;;
                *) echo "Set the RiskHub hostname without a port." >&2; exit 1 ;;
            esac ;;
        *) printf '%s' "$1" ;;
    esac
}

if [ -n "${RISKHUB_SERVER_NAME:-}" ]; then
    names="$(validate_name "$RISKHUB_SERVER_NAME")"
else
    # The local Compose demo accepts loopback and its optional LAN address.
    names="localhost 127.0.0.1 [::1] frontend"
    case "${RISKHUB_LAN_HOST:-}" in
        ''|localhost|127.0.0.1|::1|frontend) ;;
        *) lan="$(validate_name "$RISKHUB_LAN_HOST")"; names="$names $lan" ;;
    esac
fi

config="$(mktemp /var/cache/nginx/riskhub-names.XXXXXX)"
printf 'server_name %s;\n' "$names" > "$config"
mv "$config" /var/cache/nginx/riskhub-server-name.conf
