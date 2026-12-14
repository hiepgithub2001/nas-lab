# sub-report

Viewers flag wrong subtitles from the Jellyfin player; admins work through the list.

- **Viewer:** flag button next to CC → tick the wrong subtitles → Gửi.
- **Admin:** `http://<nas>:8098/`, signing in with a Jellyfin admin account.
- **Data:** `appdata/sub-report/reports.db`, dumped hourly by `scripts/backup/dump-sqlite.sh`.

The button exists only where Jellyfin's web player runs: browsers and the phone
apps on their default player. Android TV, Swiftfin and native players lack it.

| File | Role |
|---|---|
| `server.py` | API and pages, standard library only |
| `static/report.js` | The button and panel in the player |
| `static/admin.html` | The report list |
| `jellyfin-init.sh` | Adds the script to Jellyfin's `index.html` on every start |

Install or update the init script, then apply it without restarting Jellyfin:

```bash
install -m 755 services/sub-report/jellyfin-init.sh \
  appdata/jellyfin/custom-cont-init.d/60-sub-report.sh
docker exec -i jellyfin bash -s < services/sub-report/jellyfin-init.sh
```

Changes to `static/` are live on reload; `server.py` needs `docker restart sub-report`.

Tests: `python3 -m unittest discover -s tests`
