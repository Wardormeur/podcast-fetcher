# podcast-fetcher

Puts podcast episodes into the Navidrome library so they show up in Symfonium.

- `feeds.opml`: the shows (also importable into AntennaPod, Audiobookshelf, etc.)
- `fetch.py`: downloads the newest `KEEP` episodes per show, tags them
  (album/artist = show, genre = Podcast) and deletes older ones
- `Podcasts.nsp`: Navidrome smart playlist "Podcasts - unplayed", newest first
- `docker-compose.yml`: runs the fetcher every 6 hours

## Install on the server

1. Copy this folder to the server, e.g. `~/podcast-fetcher`.
2. Edit `docker-compose.yml`: replace `/path/to/music` with the host path of
   Navidrome's music folder.
3. `mkdir -p /path/to/music/Podcasts && cp Podcasts.nsp /path/to/music/Podcasts/`
4. `docker compose up -d && docker compose logs -f podcast-fetcher`
5. Wait for the next Navidrome scan (or trigger one in the web UI), then sync Symfonium.

The first run downloads up to KEEP x 15 episodes (roughly 3-5 GB with KEEP=5).
Lower KEEP first if disk space is tight.

## Notes

- Add or remove shows by editing `feeds.opml`, then `docker compose restart podcast-fetcher`.
- Only the newest KEEP episodes per show stay in the library, played or not.

## Removal safety

- Only files the script downloaded itself (listed in `Podcasts/.podcast-fetcher.json`)
  are ever removed. Anything you put in those folders is left alone.
- Nothing is removed for a show if its feed fails or comes back empty, or if
  any of its newest KEEP episodes failed to download.
- Removed episodes go to `Podcasts/.trash/` (hidden from Navidrome by `.ndignore`)
  and are deleted for good after `TRASH_DAYS` (14). To restore one, move it back.
- `DRY_RUN=1` (the default in docker-compose.yml) only logs `[dry run] would move to trash`.
  Check the logs after a few runs, then set `DRY_RUN: "0"` and `docker compose up -d`.
- Mount only the `Podcasts` subfolder (as in docker-compose.yml), never the whole
  music folder: the container then cannot touch the rest of your music.
- Resume position is kept through Navidrome bookmarks if the app uses them.
