//! Sends what the user wrote about a problem to DarLLM's page on GitHub, so nobody needs an account there.
//!
//! It goes through a small service of ours (relay/ in the repository), which alone holds the key.
//! Its address is in report_source.json and is built in. While that is empty there is no such
//! service, and the page shows no button. Only the text, the version of DarLLM and the version of
//! the system are sent, and only when the user presses send.

use std::time::Duration;

use reqwest::StatusCode;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::error::{ApiError, ApiResult};
use crate::updates;

const PAGE: &str = "https://github.com/TAXZR/DarLLM/issues";
const CONNECT: Duration = Duration::from_secs(10);
/// Longer than the service itself waits for GitHub.
const SEND: Duration = Duration::from_secs(40);

/// What the page shows; see `ReportStatus` in src/core/client.ts.
#[derive(Serialize)]
pub struct Status {
    version: String,
    system: String,
    page: &'static str,
}

pub struct Reports {
    relay: String,
    version: String,
    system: String,
    web: reqwest::Client,
}

/// The service has the same two numbers (relay/src/report.js), and has the last word.
const LEAST: usize = 10;
const MOST: usize = 4000;

/// Letters and digits that can be seen. These four are letters to Unicode, and show nothing.
fn letters(text: &str) -> usize {
    text.chars().filter(|c| c.is_alphanumeric() && !matches!(c, '\u{115F}' | '\u{1160}' | '\u{3164}' | '\u{FFA0}')).count()
}

fn system() -> String {
    let name = if cfg!(target_os = "android") { "Android API" } else if cfg!(windows) { "Windows build" } else { "Linux" };
    updates::system().map_or(name.into(), |number| format!("{name} {number}"))
}

fn offline(reason: impl ToString) -> ApiError {
    ApiError::new("report_offline", reason.to_string())
}

impl Reports {
    pub fn new(version: &str) -> Self {
        #[derive(Deserialize)]
        struct Source {
            relay: String,
        }
        let source: Source = serde_json::from_str(include_str!("report_source.json")).expect("it is part of the program");
        Self::with(source.relay, version)
    }

    fn with(relay: String, version: &str) -> Self {
        let web = reqwest::Client::builder()
            .user_agent("DarLLM")
            .https_only(!cfg!(any(test, feature = "rehearsal")))
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(CONNECT)
            .build()
            .expect("the HTTP client has no optional parts that can fail");
        Self { relay, version: version.into(), system: system(), web }
    }

    /// Asks nobody: the service hears of a user only when that user sends.
    fn status(&self) -> Status {
        Status { version: self.version.clone(), system: self.system.clone(), page: PAGE }
    }

    /// Answers the number of the report. With the same `id` it can be sent again and is still one report.
    async fn send(&self, id: &str, kind: &str, text: &str) -> ApiResult<u64> {
        if letters(text) < LEAST || text.trim().encode_utf16().count() > MOST {
            return Err(ApiError::new("report_refused", "too short or too long"));
        }
        let report = json!({ "id": id, "kind": kind, "text": text, "version": self.version, "system": self.system });
        let reply = self.web.post(&self.relay).timeout(SEND).json(&report).send().await.map_err(offline)?;
        let status = reply.status();
        let said: Value = reply.json().await.unwrap_or_default();
        if let (true, Some(number)) = (status.is_success(), said["number"].as_u64()) {
            return Ok(number);
        }
        let code = match (status, said["code"].as_str()) {
            (_, Some("closed")) => "report_closed",
            (_, Some("too_many")) => "report_limit",
            (_, Some("later")) => "report_later",
            (_, Some("full")) => "report_full",
            (_, Some("busy")) => "report_busy",
            (StatusCode::BAD_REQUEST | StatusCode::PAYLOAD_TOO_LARGE, _) => "report_refused",
            _ => "report_failed",
        };
        Err(ApiError::new(code, status.to_string()))
    }
}

#[tauri::command]
pub async fn report_status(reports: tauri::State<'_, Reports>) -> ApiResult<Status> {
    Ok(reports.status())
}

#[tauri::command]
pub async fn report_send(reports: tauri::State<'_, Reports>, id: String, kind: String, text: String) -> ApiResult<u64> {
    reports.send(&id, &kind, &text).await
}

#[cfg(test)]
mod tests {
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::sync::mpsc;

    use super::*;

    /// A service that gives these answers, one after the other, and tells what it was asked.
    fn relay(answers: &'static [(&'static str, &'static str)]) -> (String, mpsc::Receiver<String>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = format!("http://{}/", listener.local_addr().unwrap());
        let (tell, told) = mpsc::channel();
        std::thread::spawn(move || {
            for (status, body) in answers {
                let (mut stream, _) = listener.accept().unwrap();
                let mut asked = Vec::new();
                let mut part = [0; 4096];
                loop {
                    let count = stream.read(&mut part).unwrap();
                    asked.extend_from_slice(&part[..count]);
                    let text = String::from_utf8_lossy(&asked).into_owned();
                    let Some((head, sent)) = text.split_once("\r\n\r\n") else { continue };
                    let length = head.to_lowercase().lines().find_map(|line| line.strip_prefix("content-length: ")?.parse().ok()).unwrap_or(0);
                    if count == 0 || sent.len() >= length {
                        let _ = tell.send(text);
                        break;
                    }
                }
                let _ = write!(stream, "HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
            }
        });
        (address, told)
    }

    #[test]
    fn the_built_in_address_is_empty_or_safe() {
        let relay = Reports::new("1.0.0").relay;
        assert!(relay.is_empty() || (relay.starts_with("https://") && relay.ends_with('/')), "{relay}");
    }

    #[tokio::test]
    async fn only_the_text_and_the_versions_are_sent() {
        let (address, told) = relay(&[("201 Created", r#"{"number":12}"#)]);
        let reports = Reports::with(address, "1.0.1");
        assert_eq!(reports.send("an-id", "problem", "وقف المودل فجأة").await.unwrap(), 12);
        let asked = told.recv().unwrap();
        let (head, sent) = asked.split_once("\r\n\r\n").unwrap();
        assert!(head.to_lowercase().contains("content-type: application/json"));
        assert!(!head.to_lowercase().contains("origin:"));
        let sent: Value = serde_json::from_str(sent).unwrap();
        assert_eq!(sent, json!({ "id": "an-id", "kind": "problem", "text": "وقف المودل فجأة", "version": "1.0.1", "system": system() }));
    }

    #[tokio::test]
    async fn every_refusal_has_its_own_reason() {
        let (address, _told) = relay(&[
            ("503 X", r#"{"code":"closed"}"#),
            ("429 X", r#"{"code":"too_many"}"#),
            ("429 X", r#"{"code":"later"}"#),
            ("429 X", r#"{"code":"full"}"#),
            ("409 X", r#"{"code":"busy"}"#),
            ("400 X", r#"{"code":"invalid"}"#),
            ("502 X", r#"{"code":"failed"}"#),
            // Not from our service: the limit of Cloudflare itself, and a page of a hotel's network.
            ("429 X", "error code: 1027"),
            ("200 OK", "<html>"),
        ]);
        let reports = Reports::with(address, "1.0.1");
        for code in ["report_closed", "report_limit", "report_later", "report_full", "report_busy", "report_refused", "report_failed", "report_failed", "report_failed"] {
            assert_eq!(reports.send("i", "idea", "المودل يوقف").await.unwrap_err().code, code);
        }
    }

    #[tokio::test]
    async fn only_a_report_with_words_asks_the_service() {
        let gone = Reports::with("http://127.0.0.1:1/".into(), "1.0.1");
        let (hidden, long) = ("\u{3164}".repeat(50), "ا".repeat(4001));
        for wrong in ["قصير", "؟؟؟؟؟؟؟؟؟؟؟؟", hidden.as_str(), long.as_str()] {
            assert_eq!(gone.send("i", "idea", wrong).await.unwrap_err().code, "report_refused");
        }
        assert_eq!(gone.send("i", "idea", "المودل يوقف").await.unwrap_err().code, "report_offline");
    }

    /// Against the real service on this computer: `npm run try` in relay/, then
    /// `DARLLM_TEST_RELAY=http://127.0.0.1:8787/ cargo test --lib reports -- --ignored`.
    #[tokio::test]
    #[ignore = "needs the service"]
    async fn the_real_service_takes_it() {
        let reports = Reports::with(std::env::var("DARLLM_TEST_RELAY").unwrap(), "1.0.1");
        let id = "00000000-0000-4000-8000-000000000001";
        let number = reports.send(id, "problem", "المودل يوقف عند ثالث كلمة").await.unwrap();
        assert_eq!(reports.send(id, "problem", "المودل يوقف عند ثالث كلمة").await.unwrap(), number);
    }
}
