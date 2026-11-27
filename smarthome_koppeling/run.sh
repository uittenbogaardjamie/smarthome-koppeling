#!/usr/bin/with-contenv sh
# Start de koppeling. Opties staan in /data/options.json, het token in SUPERVISOR_TOKEN (door de Supervisor gezet).
# with-contenv is nodig: s6-overlay geeft de omgeving van de container (met SUPERVISOR_TOKEN) anders niet door.
set -e
cd /app
exec python3 -u -m koppeling
