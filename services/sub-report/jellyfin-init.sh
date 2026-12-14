#!/bin/bash
# Adds the subtitle-report button to Jellyfin's web player (and so to the phone
# apps, whose default player is that page). Installed as
# appdata/jellyfin/custom-cont-init.d/60-sub-report.sh, which the linuxserver
# image runs as root on every start: index.html comes fresh with each update.
#
# The script loads from port 8098 on whatever host the page was opened with.
# If that service is down the button is simply absent; Jellyfin is unaffected.
# Undo: delete the installed copy, then recreate the jellyfin container.

INDEX=/usr/share/jellyfin/web/index.html

if [ ! -f "$INDEX" ]; then
  echo "[sub-report] $INDEX not found, nothing added"
  exit 0
fi
if grep -q "data-sub-report" "$INDEX"; then
  echo "[sub-report] already in index.html"
  exit 0
fi

TAG='<script data-sub-report>(function(s){s.async=true;s.src="http://"+location.hostname+":8098/report.js";document.head.appendChild(s)})(document.createElement("script"))</script>'
sed -i "s#</head>#${TAG}</head>#" "$INDEX"

if grep -q "data-sub-report" "$INDEX"; then
  echo "[sub-report] added to index.html"
else
  echo "[sub-report] could not add to index.html (no </head>?)"
fi
