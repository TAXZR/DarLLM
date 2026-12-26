//! Brings the window back by itself if WebView2, which draws it, still crashes in spite
//! of overlay_guard. Without this a crash leaves a white window that answers nothing.

use std::time::{Duration, Instant};

use tauri::{AppHandle, Manager, WebviewWindow};
use tauri_plugin_dialog::{DialogExt, MessageDialogKind};
use webview2_com::Microsoft::Web::WebView2::Win32::{
    COREWEBVIEW2_PROCESS_FAILED_KIND, COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED,
    COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED,
};
use webview2_com::ProcessFailedEventHandler;

/// Counts the restarts in a row, so a crash at every start does not go round for ever.
const RESTARTS: &str = "DARLLM_WINDOW_RESTARTS";
const MOST: u32 = 3;
const STEADY: Duration = Duration::from_secs(120);

const MESSAGE: &str = "تعذر عرض النافذة. افتح التطبيق من جديد.";

pub fn watch(window: &WebviewWindow) -> tauri::Result<()> {
    let app = window.app_handle().clone();
    let started = Instant::now();
    window.with_webview(move |webview| {
        let handler = ProcessFailedEventHandler::create(Box::new(move |view, args| {
            let mut kind = COREWEBVIEW2_PROCESS_FAILED_KIND::default();
            if let Some(args) = args {
                unsafe { args.ProcessFailedKind(&mut kind)? };
            }
            match kind {
                COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED => restart(&app, started.elapsed()),
                COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED => {
                    if let Some(view) = view {
                        unsafe { view.Reload()? };
                    }
                }
                _ => {} // WebView2 starts its other processes again by itself.
            }
            Ok(())
        }));
        let mut token = 0;
        // Without this the window still works. It only stays white after a crash.
        let _ = unsafe { webview.controller().CoreWebView2().and_then(|view| view.add_ProcessFailed(&handler, &mut token)) };
    })
}

fn restart(app: &AppHandle, uptime: Duration) {
    let before = std::env::var(RESTARTS).ok().and_then(|count| count.parse().ok()).unwrap_or(0);
    let Some(count) = next_restart(before, uptime) else {
        let done = app.clone();
        app.dialog().message(MESSAGE).title("DarLLM").kind(MessageDialogKind::Error).show(move |_| done.exit(1));
        return;
    };
    std::env::set_var(RESTARTS, count.to_string());
    app.request_restart();
}

/// The number of this restart in its row, or nothing when there were enough.
fn next_restart(before: u32, uptime: Duration) -> Option<u32> {
    let before = if uptime < STEADY { before } else { 0 };
    (before < MOST).then_some(before + 1)
}

#[cfg(test)]
mod tests {
    use super::{next_restart, MOST, STEADY};
    use std::time::Duration;

    #[test]
    fn restarts_end_only_when_they_come_in_a_row() {
        assert_eq!(next_restart(0, Duration::ZERO), Some(1));
        assert_eq!(next_restart(MOST, Duration::from_secs(5)), None);
        assert_eq!(next_restart(MOST, STEADY), Some(1));
    }
}
