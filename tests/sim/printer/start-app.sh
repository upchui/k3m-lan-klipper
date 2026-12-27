#!/bin/sh
# Set the address and start the app the way Rinkhals does, in the printer's shell
# shellcheck source=/dev/null
. /useremain/rinkhals/.current/tools.sh
address=$(ifconfig eth0 | sed -n 's/.*inet addr:\([0-9.]*\).*/\1/p')
set_app_property 90-lan-tunnel-k3m bind_address "$address"
set_app_property 90-lan-tunnel-k3m allowed_client "$SERVER_IP"
start_app 90-lan-tunnel-k3m 5
