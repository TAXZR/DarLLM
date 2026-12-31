//! Brings a newer DarLLM from its own page on GitHub, on the computer and on the phone.
//!
//! The address and the public key are in update_source.json and are built in. Each release has an
//! update.json, which says what the release is and is signed (installer/release.py makes it). GitHub
//! alone is not trusted: whoever got into the account could publish there, but not sign. So
//! nothing of a release is shown or installed before its signature was checked, the files must
//! have the size and the SHA-256 that were signed, and a version that is not newer is ignored.

use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::Duration;

use futures_util::StreamExt;
use minisign_verify::{PublicKey, Signature};
use reqwest::StatusCode;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tokio::sync::watch;

use crate::error::{ApiError, ApiResult};

/// Seconds between tries, while nothing arrives.
const WAITS: &[u64] = &[1, 3, 8];
const MOST_TEXT: usize = 256 * 1024;

type Version = [u32; 3];

/// Where updates come from, and who must have signed them.
#[derive(Clone, Deserialize)]
struct Source {
    page: String,
    key: String,
}

impl Source {
    fn built_in() -> Self {
        #[allow(unused_mut)]
        let mut source: Self = serde_json::from_str(include_str!("update_source.json")).expect("it is part of the program");
        // For trying a whole update against a page on this computer: see docs/DEVELOPMENT.md. Never in a release.
        #[cfg(feature = "rehearsal")]
        {
            source.page = env!("DARLLM_REHEARSAL_PAGE").into();
        }
        source
    }
}

/// What the signed text says. The names of the files are not in it, because they follow from the version.
#[derive(Deserialize)]
struct Release {
    version: String,
    notes: String,
    windows: Option<Package>,
    android: Option<Package>,
}

#[derive(Clone, Deserialize)]
struct Package {
    size: u64,
    sha256: String,
    /// The oldest system that it runs on: a build number of Windows, or an API level of Android.
    min_os: Option<u32>,
}

#[derive(Clone)]
struct Offer {
    version: Version,
    notes: String,
    package: Package,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
#[allow(dead_code)] // Each program is one of them.
pub enum Device {
    Windows,
    Android,
}

impl Device {
    #[cfg(mobile)]
    const THIS: Self = Self::Android;
    #[cfg(not(mobile))]
    const THIS: Self = Self::Windows;

    fn file_name(self, version: Version) -> String {
        match self {
            Self::Windows => format!("DarLLM-Setup-{}.exe", text(version)),
            Self::Android => format!("DarLLM-{}.apk", text(version)),
        }
    }
}

/// What the page shows; see `UpdateStatus` in src/core/client.ts.
#[derive(Serialize)]
pub struct Status {
    version: String,
    page: String,
    /// False for a copy that is not from the setup file. It is told of an update, but cannot install it.
    installs: bool,
    offer: Option<Shown>,
}

#[derive(Serialize)]
struct Shown {
    version: String,
    notes: String,
    size: u64,
    /// False when this system is older than what the new version needs. It is told, and not downloaded.
    runs: bool,
    done: u64,
    /// "waiting", "running" or "ready".
    state: &'static str,
}

#[derive(Default)]
struct State {
    offer: Option<Offer>,
    done: u64,
    /// Ends the download that is running.
    running: Option<watch::Sender<bool>>,
}

pub struct Updates {
    /// Where the files go. None where they cannot be installed.
    folder: Option<PathBuf>,
    version: Version,
    device: Device,
    source: Source,
    web: reqwest::Client,
    waits: &'static [u64],
    /// The system here, in the numbers of `Package::min_os`. None when it does not say.
    system: Option<u32>,
    state: Mutex<State>,
}

#[cfg(target_os = "android")]
pub(crate) fn system() -> Option<u32> {
    let said = std::process::Command::new("/system/bin/getprop").arg("ro.build.version.sdk").output().ok()?;
    String::from_utf8(said.stdout).ok()?.trim().parse().ok()
}

#[cfg(windows)]
pub(crate) fn system() -> Option<u32> {
    use windows_sys::Win32::System::SystemInformation::OSVERSIONINFOW;
    let mut about = OSVERSIONINFOW { dwOSVersionInfoSize: size_of::<OSVERSIONINFOW>() as u32, ..Default::default() };
    // SAFETY: it only writes into `about`, whose size it was given.
    let status = unsafe { windows_sys::Wdk::System::SystemServices::RtlGetVersion(&mut about) };
    (status == 0).then_some(about.dwBuildNumber)
}

#[cfg(not(any(target_os = "android", windows)))]
pub(crate) fn system() -> Option<u32> {
    None
}

/// Exactly three plain numbers, so that nothing else can end up in an address or a path.
fn parse(version: &str) -> Option<Version> {
    let parts: Vec<u32> = version
        .split('.')
        .map(|part| part.parse().ok().filter(|number: &u32| number.to_string() == part))
        .collect::<Option<_>>()?;
    parts.try_into().ok()
}

fn text([major, minor, patch]: Version) -> String {
    format!("{major}.{minor}.{patch}")
}

fn hex(digest: impl AsRef<[u8]>) -> String {
    digest.as_ref().iter().map(|b| format!("{b:02x}")).collect()
}

fn offline(reason: impl ToString) -> ApiError {
    ApiError::new("update_offline", reason.to_string())
}

fn refused(reason: impl ToString) -> ApiError {
    ApiError::new("update_refused", reason.to_string())
}

/// GitHub keeps the files of a release at another address of its own. No other one is followed.
fn is_github(url: &reqwest::Url) -> bool {
    url.scheme() == "https"
        && url.port().is_none()
        && url.host_str().is_some_and(|host| host == "github.com" || host.ends_with(".githubusercontent.com"))
}

fn github_only() -> reqwest::redirect::Policy {
    reqwest::redirect::Policy::custom(|attempt| {
        if attempt.previous().len() > 5 || !is_github(attempt.url()) {
            return attempt.error("a redirect away from GitHub");
        }
        attempt.follow()
    })
}

fn web_client() -> reqwest::Client {
    let local = cfg!(any(test, feature = "rehearsal"));
    reqwest::Client::builder()
        .user_agent("DarLLM")
        .https_only(!local)
        .redirect(if local { reqwest::redirect::Policy::none() } else { github_only() })
        .connect_timeout(Duration::from_secs(20))
        .read_timeout(Duration::from_secs(30))
        .build()
        .expect("the HTTP client has no optional parts that can fail")
}

/// Reads update.json. An offer comes out only when the signature is right and the version is newer.
fn read(answer: &[u8], key: &str, device: Device, running: Version) -> ApiResult<Option<Offer>> {
    #[derive(Deserialize)]
    struct Signed {
        release: String,
        signature: String,
    }
    let signed: Signed = serde_json::from_slice(answer).map_err(refused)?;
    let key = PublicKey::from_base64(key).map_err(refused)?;
    let signature = Signature::decode(&signed.signature).map_err(refused)?;
    key.verify(signed.release.as_bytes(), &signature, false).map_err(refused)?;
    let release: Release = serde_json::from_str(&signed.release).map_err(refused)?;
    let version = parse(&release.version).ok_or_else(|| refused("The version is not three numbers."))?;
    let package = match device {
        Device::Windows => release.windows,
        Device::Android => release.android,
    };
    Ok(package.filter(|_| version > running).map(|package| Offer { version, notes: release.notes, package }))
}

impl Updates {
    /// `folder` belongs to this alone: what is left there of older updates is deleted.
    pub fn new(folder: Option<PathBuf>, version: &str) -> Self {
        Self::with(folder, version, Device::THIS, Source::built_in(), WAITS)
    }

    fn with(folder: Option<PathBuf>, version: &str, device: Device, source: Source, waits: &'static [u64]) -> Self {
        let version = parse(version).expect("tauri.conf.json has three numbers");
        let updates = Self { folder, version, device, source, web: web_client(), waits, system: system(), state: Mutex::default() };
        updates.clean(None);
        updates
    }

    /// Deletes what is not for `offer`. Without one, only what is not newer than this program.
    fn clean(&self, offer: Option<Version>) {
        let Some(folder) = &self.folder else { return };
        for file in fs::read_dir(folder).into_iter().flatten().flatten() {
            let name = file.file_name().to_string_lossy().into_owned();
            let name = name.trim_end_matches(".part");
            let version = name
                .trim_start_matches("DarLLM-")
                .trim_start_matches("Setup-")
                .trim_end_matches(".exe")
                .trim_end_matches(".apk");
            let keep = parse(version).is_some_and(|version| {
                name == self.device.file_name(version) && offer.map_or(version > self.version, |wanted| version == wanted)
            });
            if !keep {
                let _ = fs::remove_file(file.path());
            }
        }
    }

    fn path(&self, offer: &Offer) -> ApiResult<PathBuf> {
        let folder = self.folder.as_ref().ok_or_else(|| ApiError::new("forbidden", "This copy cannot install updates."))?;
        Ok(folder.join(self.device.file_name(offer.version)))
    }

    /// A system that does not say what it is gets the benefit of the doubt: its installer refuses too.
    fn runs(&self, package: &Package) -> bool {
        self.system.zip(package.min_os).is_none_or(|(here, needed)| here >= needed)
    }

    fn offer(&self) -> ApiResult<Offer> {
        self.state.lock().unwrap().offer.clone().ok_or_else(|| ApiError::new("not_found", "There is no update."))
    }

    pub fn status(&self) -> Status {
        let state = self.state.lock().unwrap();
        let offer = state.offer.as_ref().map(|offer| {
            let running = state.running.is_some();
            let ready = !running && self.path(offer).is_ok_and(|path| path.is_file());
            Shown {
                version: text(offer.version),
                notes: offer.notes.clone(),
                size: offer.package.size,
                runs: self.runs(&offer.package),
                done: if ready { offer.package.size } else { state.done },
                state: if running { "running" } else if ready { "ready" } else { "waiting" },
            }
        });
        Status { version: text(self.version), page: self.source.page.clone(), installs: self.folder.is_some(), offer }
    }

    /// Asks the page what its newest release is. A page without one, or none at all, has no update.
    pub async fn check(&self) -> ApiResult<()> {
        let url = format!("{}/releases/latest/download/update.json", self.source.page);
        let reply = self.web.get(url).header("Cache-Control", "no-cache").send().await.map_err(offline)?;
        let offer = match reply.status() {
            StatusCode::NOT_FOUND => None,
            status if !status.is_success() => return Err(offline(status)),
            _ => {
                let mut answer = Vec::new();
                let mut body = reply.bytes_stream();
                while let Some(part) = body.next().await {
                    answer.extend_from_slice(&part.map_err(offline)?);
                    if answer.len() > MOST_TEXT {
                        return Err(refused("update.json is too long."));
                    }
                }
                read(&answer, &self.source.key, self.device, self.version)?
            }
        };
        let mut state = self.state.lock().unwrap();
        // What is on its way, or already here, stays what the user agreed to.
        if state.running.is_some() {
            return Ok(());
        }
        if let Some(offer) = &offer {
            self.clean(Some(offer.version));
            let part = self.path(offer).ok().map(|path| part_of(&path));
            state.done = part.and_then(|part| fs::metadata(part).ok()).map_or(0, |about| about.len().min(offer.package.size));
        }
        state.offer = offer;
        Ok(())
    }

    /// Answers when it is over. What arrived is kept, so the next call goes on from there.
    pub async fn download(&self) -> ApiResult<()> {
        let offer = self.offer()?;
        let path = self.path(&offer)?;
        if !self.runs(&offer.package) {
            return Err(ApiError::new("update_too_new", "This system is older than the new version needs."));
        }
        let (stop, stopped) = watch::channel(false);
        {
            let mut state = self.state.lock().unwrap();
            if state.running.is_some() || path.is_file() {
                return Ok(());
            }
            state.running = Some(stop);
        }
        let result = self.receive(&offer, &path, stopped).await;
        self.state.lock().unwrap().running = None;
        result
    }

    pub fn stop(&self) {
        if let Some(stop) = &self.state.lock().unwrap().running {
            let _ = stop.send(true);
        }
    }

    async fn receive(&self, offer: &Offer, path: &Path, mut stop: watch::Receiver<bool>) -> ApiResult<()> {
        let part = part_of(path);
        fs::create_dir_all(path.parent().expect("it is in a folder"))?;
        let mut file = OpenOptions::new().create(true).append(true).open(&part)?;
        let mut size = file.metadata()?.len();
        let mut failures = 0;
        while size < offer.package.size {
            let before = size;
            let ended = tokio::select! {
                ended = self.receive_some(offer, &mut file, &mut size) => ended,
                _ = stop.wait_for(|stop| *stop) => return Ok(()),
            };
            if size >= offer.package.size {
                break;
            }
            let reason = match ended {
                Ok(()) => offline("The connection ended early."),
                Err(error) if error.code == "update_offline" => error,
                Err(error) => return Err(error),
            };
            failures = if size > before { 0 } else { failures + 1 };
            let Some(wait) = self.waits.get(failures) else { return Err(reason) };
            tokio::select! {
                _ = tokio::time::sleep(Duration::from_secs(*wait)) => {}
                _ = stop.wait_for(|stop| *stop) => return Ok(()),
            }
        }
        file.sync_all()?;
        drop(file);
        if !is_signed_file(&mut File::open(&part)?, &offer.package)? {
            fs::remove_file(&part)?;
            self.state.lock().unwrap().done = 0;
            return Err(ApiError::new("update_damaged", "The file is not the one that was signed."));
        }
        fs::rename(&part, path)?;
        Ok(())
    }

    /// Reads from GitHub until it ends or breaks.
    async fn receive_some(&self, offer: &Offer, file: &mut File, size: &mut u64) -> ApiResult<()> {
        let name = self.device.file_name(offer.version);
        let url = format!("{}/releases/download/v{}/{name}", self.source.page, text(offer.version));
        let mut request = self.web.get(url).header("Accept-Encoding", "identity");
        if *size > 0 {
            request = request.header("Range", format!("bytes={size}-"));
        }
        let reply = request.send().await.map_err(offline)?;
        let status = reply.status();
        if status == StatusCode::NOT_FOUND {
            return Err(ApiError::new("update_gone", status.to_string()));
        }
        if !status.is_success() {
            return Err(offline(status));
        }
        let from = format!("bytes {size}-");
        let goes_on = status == StatusCode::PARTIAL_CONTENT
            && reply.headers().get("Content-Range").is_some_and(|range| range.as_bytes().starts_with(from.as_bytes()));
        if *size > 0 && !goes_on {
            file.set_len(0)?;
            *size = 0;
        }
        let mut body = reply.bytes_stream();
        while let Some(part) = body.next().await {
            let part = part.map_err(offline)?;
            let room = (offer.package.size - *size).min(part.len() as u64) as usize;
            file.write_all(&part[..room])?;
            *size += room as u64;
            self.state.lock().unwrap().done = *size;
            if *size >= offer.package.size {
                break;
            }
        }
        Ok(())
    }

    /// The file, checked again now, because it may have waited on the disk since it arrived. As
    /// long as the returned `File` is open, no other program on Windows can change it.
    pub fn ready(&self) -> ApiResult<(File, PathBuf)> {
        let offer = self.offer()?;
        let path = self.path(&offer)?;
        if !self.runs(&offer.package) {
            return Err(ApiError::new("update_too_new", "This system is older than the new version needs."));
        }
        let mut options = OpenOptions::new();
        options.read(true);
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            const FILE_SHARE_READ: u32 = 1;
            options.share_mode(FILE_SHARE_READ);
        }
        let mut file = options.open(&path)?;
        if !is_signed_file(&mut file, &offer.package)? {
            drop(file);
            fs::remove_file(&path)?;
            self.state.lock().unwrap().done = 0;
            return Err(ApiError::new("update_damaged", "The file changed after it arrived."));
        }
        Ok((file, path))
    }
}

#[tauri::command]
pub fn update_status(updates: tauri::State<'_, Updates>) -> Status {
    updates.status()
}

#[tauri::command]
pub async fn update_check(updates: tauri::State<'_, Updates>) -> ApiResult<Status> {
    updates.check().await?;
    Ok(updates.status())
}

#[tauri::command]
pub async fn update_download(updates: tauri::State<'_, Updates>) -> ApiResult<()> {
    updates.download().await
}

#[tauri::command]
pub fn update_stop(updates: tauri::State<'_, Updates>) {
    updates.stop();
}

fn part_of(path: &Path) -> PathBuf {
    let mut name = path.as_os_str().to_owned();
    name.push(".part");
    name.into()
}

fn is_signed_file(file: &mut File, package: &Package) -> ApiResult<bool> {
    if file.metadata()?.len() != package.size {
        return Ok(false);
    }
    let mut digest = Sha256::new();
    let mut buffer = vec![0; 1 << 20];
    loop {
        match file.read(&mut buffer)? {
            0 => return Ok(hex(digest.finalize()) == package.sha256.to_lowercase()),
            count => digest.update(&buffer[..count]),
        }
    }
}

#[cfg(test)]
mod tests;
