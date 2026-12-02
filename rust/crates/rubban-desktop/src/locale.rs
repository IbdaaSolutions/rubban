//! The desktop app's language: the first of the computer's preferred languages that has a
//! catalogue, else the source locale (015 research D12). No language code is named here.

use std::time::Duration;

use rubban_core::{hostos, messages};

/// The computer's preferred languages, most preferred first, as BCP 47-ish tags.
pub fn preferred() -> Vec<String> {
    let mut tags = vec![];
    if hostos::MACOS
        && let Ok(done) =
            hostos::run_capture(&["/usr/bin/defaults", "read", "-g", "AppleLanguages"], None, Duration::from_secs(5))
    {
        tags.extend(apple_languages(&done.stdout));
    }
    for name in ["LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"] {
        for part in std::env::var(name).unwrap_or_default().split(':') {
            let tag = part.split('.').next().unwrap_or("").replace('_', "-");
            if !tag.is_empty() && tag != "C" && tag != "POSIX" {
                tags.push(tag);
            }
        }
    }
    tags
}

/// The tags in `defaults read -g AppleLanguages` output: one per line, maybe quoted, then a comma.
fn apple_languages(out: &str) -> Vec<String> {
    out.lines()
        .filter_map(|line| {
            let t = line.trim().trim_end_matches(',').trim().trim_matches('"');
            let mut parts = t.split('-');
            let first = parts.next()?;
            let ok_first = (2..=3).contains(&first.len()) && first.chars().all(|c| c.is_ascii_alphabetic());
            let ok_rest = parts.all(|p| !p.is_empty() && p.chars().all(|c| c.is_ascii_alphanumeric()));
            (ok_first && ok_rest).then(|| t.to_string())
        })
        .collect()
}

pub fn choose(tags: &[String], available: &[String]) -> String {
    for tag in tags {
        for candidate in [tag.as_str(), tag.split('-').next().unwrap_or("")] {
            if available.iter().any(|a| a == candidate) {
                return candidate.to_string();
            }
        }
    }
    messages::SOURCE_LOCALE.to_string()
}

pub fn current() -> String {
    choose(&preferred(), &messages::active_locales())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn picks_the_first_preferred_language_with_a_catalogue() {
        let tags = apple_languages("(\n    \"xx-Latn-ZZ\",\n    \"yy-ZZ\"\n)\n");
        assert_eq!(tags, ["xx-Latn-ZZ", "yy-ZZ"]);
        let available = vec!["yy".to_string()];
        assert_eq!(choose(&tags, &available), "yy");
        assert_eq!(choose(&[], &available), messages::SOURCE_LOCALE);
    }
}
