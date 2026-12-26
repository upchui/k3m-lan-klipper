# Which printer, and what of it. Read by entrypoint.sh and tunnel.sh.
# shellcheck shell=sh
#
# The page "Setup" writes the file. What is in it goes before docker/.env.
read_settings() {
    settings=/opt/printer_data/config/printer-connection.conf
    [ -r "$settings" ] || return 0
    while IFS='=' read -r key value; do
        case $value in *[!A-Za-z0-9.-]*) continue ;; esac
        case $key in
            PRINTER_IP) export PRINTER_IP="$value" ;;
            ACE_TUNNEL) export ACE_TUNNEL="$value" ;;
            SCREEN) export SCREEN="$value" ;;
        esac
    done < "$settings"
}
