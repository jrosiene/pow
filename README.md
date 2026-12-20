# Where's the pow

Snowboarding trip planner for the Seattle area: ranks WA resorts (plus Whistler) and a short library of backcountry tours using resort reports, NWAC avalanche and mountain-weather forecasts, Avalanche Canada, Open-Meteo model forecasts, and NRCS SNOTEL snowpack.

**Live:** [pow.jrlab.org](https://pow.jrlab.org)

## Layout

```
site/index.html   — the app (static; scoring runs in the browser)
site/data.json    — collected data snapshot, regenerated daily
refresh.py        — collector (Python stdlib only): python3 refresh.py [out.json]
update.sh         — refresh + validate + commit + push (used by the timer)
systemd/          — user service + timer that run update.sh daily on jrlab
```

## Deploy

Cloudflare Pages builds from `main` with no build command and output directory `site`.
On jrlab a systemd user timer runs `update.sh` at ~5:30 AM; it amends a single
"Daily data refresh" commit at the tip of `main` and force-pushes, so the repo doesn't
accumulate a copy of data.json per day.

```bash
mkdir -p ~/.config/systemd/user
ln -sf ~/Projects/pow/systemd/pow-refresh.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now pow-refresh.timer
systemctl --user start pow-refresh.service   # run now
journalctl --user -u pow-refresh -n 50        # logs
```

## Traffic / leave-by times

Drive-time predictions come from the TomTom Routing API (typical traffic for each weekday and
departure time, from downtown Seattle). The free key lives outside the repo:

```bash
mkdir -p ~/.config/pow && (umask 077; echo YOUR_KEY > ~/.config/pow/tomtom.key)
```

Without a key the collector skips TomTom and the page falls back to static drive times.
Each refresh makes ~800 routing requests (free tier: 2,500/day) and takes ~7 minutes.
Mountain pass conditions and restrictions come from WSDOT's public real-time service.

## Local preview

```bash
python3 -m http.server -d site 8765
```
