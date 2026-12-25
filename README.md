# CD Plus Live

Live data for the **CD Plus (سی دی پلاس)** offline Android app, kept in a separate repo from `moviebrowser-data` so catalog publishes never delete these files.

- `series_schedules.json` — Catalog-matched live series continuation & next-episode schedules built daily via GitHub Actions from **TVMaze** (primary) + **IMDb GraphQL** (fallback). Covers foreign, Turkish, and Iranian series automatically, including any newly added series in `moviebrowser-data`.
  - Raw: https://raw.githubusercontent.com/martialpeak/cdplus-live/main/series_schedules.json
- `shop_status.json` — Live shop open/closed status and customer announcement banner.
  - Raw: https://raw.githubusercontent.com/martialpeak/cdplus-live/main/shop_status.json