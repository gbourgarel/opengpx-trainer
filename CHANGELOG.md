# Changelog

What changes for riders, newest first. The section of a version becomes the notes of its GitHub
release (`.github/workflows/release.yml`).

## Unreleased

- **Metric / imperial display units**: Profile → Rider & bike → Units switches weights, speeds,
  distances, elevations, wind, temperature and the speed-model lengths between metric and
  imperial; calculations and FIT files stay metric.

## 1.1.0 (2026-12-31)

### New

- **Phone layout**: tabs at the bottom, a sensor panel, its own ride screen, and the 3D view by
  turning the phone or swiping.
- Link to Garmin Connect's import page after a ride.
- The FIT file tells the role of each Bluetooth sensor.

### Fixed

- Long routes keep their hairpins and roundabouts on the map and in 3D.
- A single absurd sensor value no longer makes a ride impossible to save.
- GPX and workout files that are not in UTF-8 keep their accents.
- A route is ridden under its name in the library.
- A ride ready to start is kept when reconnecting the sensors fails.
- No more "Cannot restore the ride view" after Stop.
- The map and the power dial are visible again in a portrait window.
- 3D view: another imagery source is used where IGN sends a blank tile.
- Security: MapLibre GL update (GHSA-jrc7-96c5-q579).

### Experimental, off by default

- **Hosted version**: the ride and the Bluetooth sensors run in the browser (`--browser-engine`),
  with one account per rider, by invitation (`--accounts`). See the README.

## 1.0.2 (2026-12-06)

### New

- **Start a ride** on the Ride tab: a workout, a route or both in one click, or a free ride at a
  power set by hand. **Ride again** lists the last rides.
- Rename a ride, and get its FIT file with a link to Strava after the ride.
- "None" for a missing power meter or heart-rate strap; no ANT+ stick is needed for them.
- The FIT file names the maker and model of Bluetooth sensors.
- "Saving the ride…" is shown after Stop.
- The Help tab and `--version` show the installed version.

### Fixed

- A ride recovered after a crash keeps its sensors.
- A message is shown when the 3D view cannot start (no WebGL).

## 1.0.1 (2026-11-27)

- User guide in a new Help tab, and a step-by-step install guide (English, French).

## 1.0.0 (2026-11-27)

- First release.
