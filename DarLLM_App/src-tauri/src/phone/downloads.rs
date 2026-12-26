//! Brings a model to the phone, one at a time, in the background.
//!
//! A download that was cut goes on from where it stopped, also after a restart:
//! its .part file is all that it needs.

use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use futures_util::StreamExt;
use reqwest::StatusCode;
use serde::Serialize;
use sha2::{Digest, Sha256};
use tokio::sync::watch;

use super::catalog::{Model, Shelf};
use super::{device, OnWork, Work, Working};
use crate::error::{ApiError, ApiResult};

const SPARE: u64 = 1_000_000_000; // A full phone stops working well.
const WAITS: &[u64] = &[1, 2, 4, 8, 15, 30, 30, 30];

#[derive(Clone, Serialize)]
pub struct Job {
    id: String,
    kind: &'static str,
    total: u64,
    done: u64,
    /// "running", "checking", and at the end "done", "paused" or "failed".
    state: &'static str,
    error: Option<String>,
    speed: f64,
}

/// Why a download ended early.
enum End {
    Paused,
    Failed(ApiError),
}

impl<E: Into<ApiError>> From<E> for End {
    fn from(error: E) -> Self {
        End::Failed(error.into())
    }
}

struct Running {
    stop: watch::Sender<bool>,
    task: tauri::async_runtime::JoinHandle<()>,
}

pub struct Downloads {
    shelf: Shelf,
    web: reqwest::Client,
    on_work: OnWork,
    job: Arc<Mutex<Option<Job>>>,
    running: Mutex<Option<Running>>,
    /// Seconds between tries, while nothing arrives.
    pub waits: &'static [u64],
}

struct Task {
    shelf: Shelf,
    web: reqwest::Client,
    model: Model,
    job: Arc<Mutex<Option<Job>>>,
    stop: watch::Receiver<bool>,
    waits: &'static [u64],
}

impl Downloads {
    pub fn new(shelf: Shelf, web: reqwest::Client, on_work: OnWork) -> Self {
        Self { shelf, web, on_work, job: Arc::default(), running: Mutex::default(), waits: WAITS }
    }

    pub fn job(&self) -> Option<Job> {
        self.job.lock().unwrap().clone()
    }

    pub fn start(&self, model: Model) -> ApiResult<()> {
        let mut running = self.running.lock().unwrap();
        if running.as_ref().is_some_and(|r| !r.task.inner().is_finished()) {
            return Err(ApiError::new("model_busy", "Another model is on its way."));
        }
        if self.shelf.is_installed(&model) {
            return Err(ApiError::new("model_busy", "This model is here already."));
        }
        let done = self.shelf.downloaded(&model);
        self.shelf.begin(&model)?;
        if device::disk_free(&self.shelf.part(&model).with_file_name("")) < model.size.saturating_sub(done) + SPARE {
            if done == 0 {
                self.shelf.remove(&model)?;
            }
            return Err(ApiError::new("disk_full", "There is not enough free space for this model."));
        }
        *self.job.lock().unwrap() = Some(Job {
            id: model.id.clone(),
            kind: "download",
            total: model.size,
            done,
            state: "running",
            error: None,
            speed: 0.0,
        });
        let (stop, stopped) = watch::channel(false);
        let task = Task { shelf: self.shelf.clone(), web: self.web.clone(), model, job: self.job.clone(), stop: stopped, waits: self.waits };
        let working = Working::start(&self.on_work, Work::Download);
        let task = tauri::async_runtime::spawn(async move {
            let _working = working;
            let result = task.run().await;
            task.update(|job| {
                job.speed = 0.0;
                match result {
                    Ok(()) => job.state = "done",
                    Err(End::Paused) => job.state = "paused",
                    Err(End::Failed(error)) => {
                        job.state = "failed";
                        job.error = Some(error.code);
                    }
                }
            });
        });
        *running = Some(Running { stop, task });
        Ok(())
    }

    /// Stops, and keeps what is already here.
    pub async fn pause(&self) {
        let running = self.running.lock().unwrap().take();
        if let Some(running) = running {
            let _ = running.stop.send(true);
            let _ = running.task.await;
        }
    }

    /// Deletes an unfinished download.
    pub async fn discard(&self, model: &Model) -> ApiResult<()> {
        if self.job().is_some_and(|job| job.id == model.id) {
            self.pause().await;
            *self.job.lock().unwrap() = None;
        }
        if self.shelf.is_installed(model) {
            return Err(ApiError::new("model_busy", "This model is complete. Remove it as a model instead."));
        }
        self.shelf.remove(model)
    }
}

impl Task {
    fn update(&self, change: impl FnOnce(&mut Job)) {
        if let Some(job) = self.job.lock().unwrap().as_mut() {
            change(job);
        }
    }

    fn stopped(&self) -> bool {
        *self.stop.borrow()
    }

    async fn run(&self) -> Result<(), End> {
        let part = self.shelf.part(&self.model);
        let mut digest = Sha256::new();
        let mut size = 0;
        if part.is_file() {
            self.update(|job| job.state = "checking");
            let mut file = fs::File::open(&part)?;
            let mut buffer = vec![0; 1 << 20];
            loop {
                let count = file.read(&mut buffer)?;
                if count == 0 {
                    break;
                }
                digest.update(&buffer[..count]);
                size += count as u64;
                tokio::task::yield_now().await;
                if self.stopped() {
                    return Err(End::Paused);
                }
            }
            self.update(|job| job.state = "running");
        }
        let mut file = OpenOptions::new().create(true).append(true).open(&part)?;
        let mut failures = 0;
        while size < self.model.size {
            let before = size;
            let reason = match self.receive(&mut file, &mut digest, &mut size).await {
                Ok(()) => ApiError::new("offline", "The connection ended early."),
                Err(End::Failed(error)) if error.code == "offline" => error,
                Err(end) => return Err(end),
            };
            if size >= self.model.size {
                break;
            }
            failures = if size > before { 0 } else { failures + 1 };
            if failures > self.waits.len() {
                return Err(End::Failed(reason));
            }
            self.update(|job| job.speed = 0.0);
            let wait = Duration::from_secs(self.waits[failures.saturating_sub(1)]);
            let mut stop = self.stop.clone();
            tokio::select! {
                _ = tokio::time::sleep(wait) => {}
                _ = stop.wait_for(|stop| *stop) => return Err(End::Paused),
            }
        }
        file.sync_all()?;
        let found: String = digest.finalize().iter().map(|b| format!("{b:02x}")).collect();
        if size != self.model.size || found != self.model.sha256 {
            fs::remove_file(&part)?;
            self.update(|job| job.done = 0);
            return Err(End::Failed(ApiError::new("download_damaged", "The file is not the one in the list.")));
        }
        fs::rename(&part, self.shelf.path(&self.model))?;
        Ok(())
    }

    /// Reads from the server until it ends or breaks.
    async fn receive(&self, file: &mut fs::File, digest: &mut Sha256, size: &mut u64) -> Result<(), End> {
        let offline = |e: reqwest::Error| End::Failed(ApiError::new("offline", e.to_string()));
        let mut request = self.web.get(&self.model.url).header("Accept-Encoding", "identity");
        if *size > 0 {
            request = request.header("Range", format!("bytes={size}-"));
        }
        let mut stop = self.stop.clone();
        let reply = tokio::select! {
            reply = request.send() => reply.map_err(offline)?,
            _ = stop.wait_for(|stop| *stop) => return Err(End::Paused),
        };
        let status = reply.status();
        if status.is_server_error() || matches!(status, StatusCode::REQUEST_TIMEOUT | StatusCode::TOO_MANY_REQUESTS) {
            return Err(End::Failed(ApiError::new("offline", status.to_string())));
        }
        if !status.is_success() {
            return Err(End::Failed(ApiError::new("download_refused", status.to_string())));
        }
        let goes_on = reply
            .headers()
            .get("Content-Range")
            .and_then(|v| v.to_str().ok())
            .is_some_and(|v| v.starts_with(&format!("bytes {size}-")));
        // A server that cannot go on from the middle sends all of it again.
        let mut known = if *size > 0 && !(status == StatusCode::PARTIAL_CONTENT && goes_on) { *size } else { 0 };
        let mut body = reply.bytes_stream();
        let (mut since, mut arrived) = (Instant::now(), 0u64);
        loop {
            let part = tokio::select! {
                part = body.next() => part,
                _ = stop.wait_for(|stop| *stop) => return Err(End::Paused),
            };
            let Some(part) = part else { return Ok(()) };
            let part = part.map_err(offline)?;
            let skip = known.min(part.len() as u64);
            known -= skip;
            let room = (self.model.size - *size) as usize;
            let part = &part[skip as usize..];
            let part = &part[..part.len().min(room)];
            file.write_all(part)?;
            digest.update(part);
            *size += part.len() as u64;
            arrived += part.len() as u64;
            let passed = since.elapsed().as_secs_f64();
            self.update(|job| {
                job.done = *size;
                if passed >= 1.0 {
                    let speed = arrived as f64 / passed;
                    job.speed = if job.speed > 0.0 { 0.8 * job.speed + 0.2 * speed } else { speed };
                }
            });
            if passed >= 1.0 {
                (since, arrived) = (Instant::now(), 0);
            }
            if *size >= self.model.size {
                return Ok(());
            }
        }
    }
}
