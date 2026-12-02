# rubban-desktop

A binary only (`rubban-desktop [--no-tray] [--at-login]`); nothing is exported to other crates.

- One tao event loop on the main thread owns the window + wry webview (macOS), the tray-icon
  icon and the muda menus. Workers (server actions, the 2 s poll, `show_board`) send
  `tray::UserEvent`s through an `EventLoopProxy`; questions come back over an mpsc channel
  from a non-blocking NSAlert sheet.
- `server.rs`: a local subset of Python `service.runner` (`running_pid`, `listening_url`,
  `foreign_version`, `start_detached`, `stop`, `wait_running`, `Runner: autostart::ServiceRunner`).
  Switch to `rubban_service::runner` when it lands. The service argv is
  `[<rub beside this exe, else on PATH>, "rubban.service"]` (what `rub` sets); "ours" in
  `foreign_version` = recorded `version` == CARGO_PKG_VERSION and recorded `python` == that rub path.
- Files: `<runtime>/desktop.lock`, `<runtime>/desktop.show` (single instance, as Python),
  `<state>/desktop-web` (web context dir; on macOS the cookies live in a fixed
  `WKWebsiteDataStore` identifier, macOS 14+).
- SIGTERM/SIGINT quit like Quit (the server keeps running).
