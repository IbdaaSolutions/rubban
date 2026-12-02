//! Embeds the repository's `i18n/<locale>/<namespace>.json` catalogue into the binary
//! (Constitution XI: the locale set is data, so every folder found is embedded).

use std::fmt::Write as _;
use std::path::PathBuf;

fn main() {
    let manifest = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap());
    let root = manifest.join("../../../i18n").canonicalize().expect("i18n/ at the repository root");
    println!("cargo:rerun-if-changed={}", root.display());
    let mut entries = Vec::new();
    for loc in std::fs::read_dir(&root).unwrap().flatten() {
        let name = loc.file_name().to_string_lossy().into_owned();
        if !loc.path().is_dir() || name.starts_with('.') || name.starts_with('_') {
            continue;
        }
        println!("cargo:rerun-if-changed={}", loc.path().display());
        for f in std::fs::read_dir(loc.path()).unwrap().flatten() {
            let p = f.path();
            if p.extension().and_then(|e| e.to_str()) != Some("json") {
                continue;
            }
            println!("cargo:rerun-if-changed={}", p.display());
            let ns = p.file_stem().unwrap().to_string_lossy().into_owned();
            entries.push((name.clone(), ns, p));
        }
    }
    entries.sort();
    let mut out = String::from("pub(crate) static EMBEDDED: &[(&str, &str, &str)] = &[\n");
    for (loc, ns, p) in entries {
        writeln!(out, "    ({loc:?}, {ns:?}, include_str!({:?})),", p.display().to_string()).unwrap();
    }
    out.push_str("];\n");
    let dest = PathBuf::from(std::env::var("OUT_DIR").unwrap()).join("i18n_embedded.rs");
    std::fs::write(dest, out).unwrap();
}
