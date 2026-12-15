#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use tauri::{Url, WebviewUrl, WebviewWindowBuilder};

fn service_url(value: &str) -> Result<Url, &'static str> {
    let url = Url::parse(value).map_err(|_| "Invalid AEGIS_WEB_ORIGIN")?;
    if url.scheme() != "https"
        || url.host_str().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.path() != "/"
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err("Expected a bare HTTPS origin");
    }
    Ok(url)
}

fn main() {
    let url = service_url(env!("AEGIS_WEB_ORIGIN")).expect("Invalid desktop server address");
    let origin = url.origin();
    tauri::Builder::default()
        .setup(move |app| {
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .title("AegisBridge")
                .inner_size(1280.0, 820.0)
                .min_inner_size(800.0, 560.0)
                .on_navigation(move |next| next.origin() == origin)
                .build()?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("Unable to start AegisBridge");
}

#[test]
fn accepts_only_https_origins() {
    assert!(service_url("https://demo.example.org:8443").is_ok());
    for invalid in ["http://demo.example.org", "https://user@example.org",
                    "https://example.org/login", "https://example.org/?key=1",
                    "file:///tmp/index.html"] {
        assert!(service_url(invalid).is_err());
    }
}
