# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.1] - 2026-12-07

### Fixed

- **Numeric dates in 37 more locales.** The day, month and year order of the session was lost for formats such as
  `%e.%m.%Y` (Bulgarian), `%-d/%-m/%y` (Catalan, Czech), `%d/%m/%Ey` (Thai) or `%d %b, %Y` (Arabic), so `3/4` was read
  in dateparser's own order instead of the session's.
- **Japanese and Chinese month and day.** `12月24日` was read as the year 2112 in Japanese and not at all in Chinese:
  the day is now read from the language's own CLDR pattern.
- **Traditional Chinese and Serbian in Latin script.** A `zh_TW`, `zh_HK` or `sr@latin` session read only the
  simplified (`後天` and `週五` were not dates) or the Cyrillic form.
- **A German `am Freitag` no longer leaves `am` in the task title.**
- The Wikipedia keyword (`w`) of a Filipino session opened `fil.wikipedia.org`, which does not exist; it opens `tl`.

## [0.2.0] - 2026-12-06

### Changed

- **Google suggestions are off by default.** What you type in the GNOME search is no longer sent to
  `suggestqueries.google.com` until you turn **Google suggestions** on in the extension's preferences. The daemon
  still reads the switch itself before every search.

### Added

- Results that are not web or mail addresses (`ssh:`, `steam:`, `file:`, `javascript:`...) are refused by the daemon and
  by the extension, so a bookmark, a history entry or a page cannot start another program. The same rule applies to
  what the Gemini page asks the desktop to open, and the page cannot navigate the drawer to a local file.
- The drawer's microphone is muted while the drawer is hidden and given back when it is shown; the web inspector is
  off; the drawer's profile folder (Gemini sign-in cookies) is readable by its owner only.
- Calls to `whisper-server` never go through a proxy, and the server answers on a secret path chosen at each start, so
  another local process cannot send it audio. A cut multi-byte character in its answer no longer stops the server.
- Errors reach the Shell as translated sentences chosen by the kind of failure, never the raw text of an exception.
- Calendar, Tasks and the daily summary wait and retry on a failure (with Google's `Retry-After`), the Online Accounts
  token is requested once for all callers, and the summary is re-armed after a suspend.
- Chrome and Chromium history is read in place, read-only and incrementally, instead of being copied to the cache
  folder; the first of `~/.config/google-chrome`, `~/.config/chromium` that exists is used.
- Right-to-left languages: the drawer opens from the left edge and slides to the left.
- The text of a query or a task put inside a translated sentence is isolated for bidirectional text; search ignores
  compatibility forms (full-width letters, ligatures) and compares canonically equivalent texts as equal.
- A browser launched from a result is raised (xdg-activation token of the click or key press) instead of announced.
- Tasks and cache files are written readable by their owner only.
- The tests that start a private D-Bus bus use a private HOME and XDG folders, so a dconf service started on it cannot
  touch the real settings of the person running them.

### Fixed

- The repository description and the README no longer present suggestions as a default feature.

## [0.1.1] - 2026-10-20

First published release: 0.1.0 was tagged but never released. Its tag, pushed together with the first push of the
branch, did not start the release workflow, and the CI ShellCheck job failed on the older ShellCheck of the Ubuntu
runner (a warning disabled under its 0.11 code only). The project was renamed from "Google Hub" to Omnishell before
this release.

### Added

- **Google in the GNOME search**: "Search on Google" and "Ask Gemini" rows, Google suggestions, direct addresses,
  keyword searches (`yt`, `maps`, `w`, `gh`, `drive`, your own in `keywords.json`), Chrome or Chromium bookmarks and
  history, Google Calendar events and Google Tasks, and `t <task> [date]` to create a task.
- **Google suggestions switch** in the preferences window (GSettings key `search-suggestions`, on by default): when
  off, the daemon sends no suggestion request at all.
- **Gemini drawer**: the Gemini web app in a drawer that slides in from the right edge of the screen under the
  pointer (Super+G or the top bar icon), prepared in the background so it opens already drawn, hidden from Alt+Tab,
  the dock and the overview, with an offline state.
- **Local voice dictation** with whisper.cpp: Super+Shift+G asks Gemini by voice; the microphone button inside Gemini
  uses the same local engine. Nothing is sent to a speech service.
- **Tasks in the clock menu**: overdue, today and next 7 days, tick to complete, "+ Add a task", offline queue,
  and a daily summary notification.
- Calendar and Tasks use the Google account of GNOME Online Accounts: no OAuth project or key to create.
- English and French user interface; dates read and shown in the session language.
- One-line installer that downloads a pinned release and checks its sha256, dependency detection for Debian/Ubuntu,
  Fedora and Arch, checksum-verified model download, `uninstall.sh` (keeps your settings unless `--purge`) and
  `verify.sh`.
- `scripts/pack.sh` builds the extension zip for extensions.gnome.org.

## [0.1.0] - 2026-10-20

Tagged, not released (see 0.1.1).

[Unreleased]: https://github.com/maximeallanic/omnishell/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/maximeallanic/omnishell/releases/tag/v0.1.1
[0.1.0]: https://github.com/maximeallanic/omnishell/releases/tag/v0.1.0
