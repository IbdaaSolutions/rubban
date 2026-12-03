//! Rubban core: locations, configuration, i18n messages, the SQLite store, discovery and the
//! low-level tmux/lock helpers. Ported from the Python package `rubban` (see each module's doc).

pub mod autostart;
pub mod config;
pub mod discovery;
pub mod hostos;
pub mod launch;
pub mod messages;
pub mod paths;
pub mod state;
pub mod store;
pub mod updates;
pub mod versioncheck;
