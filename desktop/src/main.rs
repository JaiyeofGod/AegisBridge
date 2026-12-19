#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use tauri::{Url, WebviewUrl, WebviewWindowBuilder};

fn local_navigation(url: &Url) -> bool {
    if !url.username().is_empty() || url.password().is_some() {
        return false;
    }
    match (url.scheme(), url.host_str()) {
        ("http", Some("127.0.0.1")) => matches!(url.port(), Some(8787 | 8788)),
        // Tauri's bundled local asset origin on Linux/macOS and Windows.
        ("tauri", Some("localhost")) => url.port().is_none(),
        ("http", Some("tauri.localhost")) => url.port().is_none(),
        _ => false,
    }
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("AegisBridge")
                .inner_size(1200.0, 800.0)
                .min_inner_size(760.0, 560.0)
                .on_navigation(local_navigation)
                .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
                .build()?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("Unable to start AegisBridge");
}

#[test]
fn accepts_only_local_workspace_and_bundled_asset_origins() {
    for valid in [
        "http://127.0.0.1:8788/signin",
        "http://127.0.0.1:8787/overview",
        "tauri://localhost/index.html",
        "http://tauri.localhost/index.html",
    ] {
        assert!(local_navigation(&Url::parse(valid).unwrap()), "{valid}");
    }
    for invalid in [
        "https://example.org", "http://192.168.1.5:8788",
        "http://127.0.0.1:8000", "http://localhost:8788",
        "http://user@127.0.0.1:8788", "http://127.0.0.1.evil.test:8788",
        "https://127.0.0.1:8788", "file:///tmp/index.html",
        "http://tauri.localhost:8080/index.html",
    ] {
        assert!(!local_navigation(&Url::parse(invalid).unwrap()), "{invalid}");
    }
}
