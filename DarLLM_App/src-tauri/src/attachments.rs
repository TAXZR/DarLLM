//! Core reads only its own workspace, so chosen files are copied there first and
//! removed after the answer. Only copies made here can be removed.

use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

use serde::Serialize;

use crate::error::{ApiError, ApiResult};
use crate::profile::random_hex;

/// Types that show content. Everything else could run code when opened.
const SAFE_TO_OPEN: [&str; 48] = [
    "pdf", "txt", "md", "csv", "json", "xml", "log", "rtf", "epub", "doc", "docx", "odt", "ppt", "pptx", "odp", "xls",
    "xlsx", "ods", "png", "jpg", "jpeg", "webp", "bmp", "gif", "heic", "tiff", "mp3", "wav", "m4a", "ogg", "flac", "mp4",
    "mkv", "mov", "webm", "avi", "zip", "heif", "avif", "tif", "aac", "opus", "wmv", "m4v", "3gp",
    "oga", "wma", "amr",
];

const MB: u64 = 1024 * 1024;

/// The tools take a video or a book as large as people have them. Other files are read whole.
fn most_bytes(path: &Path) -> u64 {
    let kind = path.extension().map(|kind| kind.to_string_lossy().to_lowercase()).unwrap_or_default();
    match kind.as_str() {
        "pdf" => 500 * MB,
        "mp3" | "wav" | "m4a" | "aac" | "ogg" | "oga" | "opus" | "flac" | "wma" | "amr" | "3gp" | "mp4" | "m4v" | "mov"
        | "mkv" | "webm" | "avi" | "wmv" => 4096 * MB,
        _ => 100 * MB,
    }
}

#[derive(Debug, Serialize)]
pub struct Attachment {
    path: PathBuf,
    name: String,
}

pub struct Staging {
    /// Empty until Core and its data are found.
    folder: OnceLock<PathBuf>,
    copies: Mutex<HashSet<PathBuf>>,
    /// Sent with a message that is still being answered.
    sent: Mutex<HashSet<PathBuf>>,
}

impl Staging {
    pub fn new(folder: Option<PathBuf>) -> Self {
        let staging = Self { folder: OnceLock::new(), copies: Mutex::default(), sent: Mutex::default() };
        folder.into_iter().for_each(|folder| staging.place(folder));
        staging
    }

    /// Says where the copies go, when that was not known at the start.
    pub fn place(&self, folder: PathBuf) {
        let _ = self.folder.set(folder);
    }

    pub fn add(&self, sources: &[PathBuf]) -> ApiResult<Vec<Attachment>> {
        let failed = |e: std::io::Error| ApiError::new("file_failed", e.to_string());
        let folder = self.folder.get().ok_or_else(|| ApiError::down("Core was not found."))?;
        fs::create_dir_all(folder).map_err(failed)?;
        let files: Vec<&PathBuf> = sources.iter().filter(|p| p.is_file()).collect();
        if files.is_empty() && !sources.is_empty() {
            return Err(ApiError::new("not_a_file", "Only files can be attached, not folders."));
        }
        for source in &files {
            if fs::metadata(source).map_err(failed)?.len() > most_bytes(source) {
                return Err(ApiError::new("file_too_large", "The file is too large."));
            }
        }
        let mut added = Vec::new();
        for source in files {
            let name = source.file_name().unwrap_or_default().to_string_lossy().into_owned();
            // Its own folder, so two files with one name both keep it.
            let home = folder.join(random_hex(8));
            fs::create_dir_all(&home).map_err(failed)?;
            let target = home.join(&name);
            fs::copy(source, &target).map_err(failed)?;
            self.copies.lock().unwrap().insert(target.clone());
            added.push(Attachment { path: target, name });
        }
        Ok(added)
    }

    pub fn discard(&self, paths: &[PathBuf]) {
        let mut copies = self.copies.lock().unwrap();
        for path in paths {
            if copies.remove(path) {
                remove(path);
            }
        }
    }

    /// Files that were sent belong to the conversation and outlive this run.
    pub fn keep(&self, paths: &[PathBuf]) {
        let mut copies = self.copies.lock().unwrap();
        for path in paths {
            copies.remove(path);
        }
    }

    /// Until the answer ends the page cannot say what to keep, and the window may close before that.
    pub fn sending(&self, paths: &[PathBuf], now: bool) {
        let mut sent = self.sent.lock().unwrap();
        for path in paths {
            if now {
                sent.insert(path.clone());
            } else {
                sent.remove(path);
            }
        }
    }

    /// Returns the path only for a file inside the attachments folder that is not a program.
    pub fn openable(&self, path: &Path) -> ApiResult<PathBuf> {
        let missing = || ApiError::new("not_found", "The file is not here any more.");
        let folder = self.folder.get().and_then(|f| dunce::canonicalize(f).ok()).ok_or_else(missing)?;
        let path = dunce::canonicalize(path).map_err(|_| missing())?;
        if !path.starts_with(&folder) || !path.is_file() {
            return Err(missing());
        }
        // Windows ignores trailing dots and spaces, so "a.exe." is a program too.
        let name = path.file_name().unwrap_or_default().to_string_lossy().to_lowercase();
        let kind = name.trim_end_matches(['.', ' ']).rsplit_once('.').map(|(_, kind)| kind.to_string());
        match kind {
            Some(kind) if SAFE_TO_OPEN.contains(&kind.as_str()) => Ok(path),
            _ => Err(ApiError::new("not_safe", "This type of file could run a program.")),
        }
    }

    pub fn clear(&self) {
        let sent = self.sent.lock().unwrap();
        for path in self.copies.lock().unwrap().drain().filter(|path| !sent.contains(path)) {
            remove(&path);
        }
    }
}

/// Copies beside the target first, so a copy that fails never replaces the user's older file.
pub fn copy_to(source: &Path, target: &Path) -> ApiResult<()> {
    let failed = |e: std::io::Error| ApiError::new("file_failed", e.to_string());
    let name = target.file_name().unwrap_or_default().to_string_lossy();
    let part = target.with_file_name(format!("{name}.{}.part", random_hex(4)));
    let copied = fs::copy(source, &part).and_then(|_| fs::rename(&part, target));
    if copied.is_err() {
        let _ = fs::remove_file(&part);
    }
    copied.map_err(failed)
}

fn remove(copy: &Path) {
    let _ = fs::remove_file(copy);
    if let Some(home) = copy.parent() {
        let _ = fs::remove_dir(home); // Fails, as it should, when something else is inside.
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn copies_are_unique_and_only_copies_are_removed() {
        let dir = tempfile::tempdir().unwrap();
        let source = dir.path().join("محاضرة.pdf");
        fs::write(&source, "x").unwrap();
        let staging = Staging::new(Some(dir.path().join("workspace")));
        let first = staging.add(&[source.clone(), dir.path().to_path_buf()]).unwrap();
        let second = staging.add(std::slice::from_ref(&source)).unwrap();
        assert_eq!((first.len(), second.len()), (1, 1));
        assert_eq!(second[0].name, "محاضرة.pdf");
        assert_ne!(first[0].path, second[0].path);
        staging.discard(&[source.clone(), first[0].path.clone()]);
        assert!(source.exists());
        assert!(!first[0].path.exists());
        let sent = staging.add(std::slice::from_ref(&source)).unwrap();
        staging.keep(&[sent[0].path.clone()]);
        let answering = staging.add(std::slice::from_ref(&source)).unwrap();
        staging.sending(&[answering[0].path.clone()], true);
        let refused = staging.add(&[source]).unwrap();
        staging.sending(&[refused[0].path.clone()], true);
        staging.sending(&[refused[0].path.clone()], false);
        staging.clear();
        assert!(!second[0].path.exists());
        assert!(!refused[0].path.exists());
        assert!(sent[0].path.exists());
        assert!(answering[0].path.exists());
    }

    #[test]
    fn a_saved_copy_replaces_a_file_only_when_it_is_whole() {
        let dir = tempfile::tempdir().unwrap();
        let (source, target) = (dir.path().join("مدموج.pdf"), dir.path().join("نسختي.pdf"));
        fs::write(&source, "new").unwrap();
        fs::write(&target, "old").unwrap();
        assert_eq!(copy_to(&dir.path().join("gone.pdf"), &target).unwrap_err().code, "file_failed");
        assert_eq!(fs::read_to_string(&target).unwrap(), "old");
        copy_to(&source, &target).unwrap();
        assert_eq!(fs::read_to_string(&target).unwrap(), "new");
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 2);
    }

    #[test]
    fn videos_and_books_may_be_larger_than_other_files() {
        for (name, most) in [("a.MP4", 4096), ("a.pdf", 500), ("a.docx", 100), ("a", 100)] {
            assert_eq!(most_bytes(Path::new(name)), most * MB);
        }
    }

    #[test]
    fn only_documents_inside_the_folder_can_be_opened() {
        let dir = tempfile::tempdir().unwrap();
        let folder = dir.path().join("workspace");
        let staging = Staging::new(Some(folder.clone()));
        fs::create_dir_all(&folder).unwrap();
        for name in ["a.pdf", "a.exe", "a.pdf.lnk", "a.py", "noext"] {
            fs::write(folder.join(name), "x").unwrap();
        }
        let outside = dir.path().join("b.pdf");
        fs::write(&outside, "x").unwrap();
        assert!(staging.openable(&folder.join("a.pdf")).is_ok());
        for name in ["a.exe", "a.pdf.lnk", "a.py", "noext"] {
            assert_eq!(staging.openable(&folder.join(name)).unwrap_err().code, "not_safe");
        }
        for path in [outside, folder.join("../b.pdf"), folder.join("gone.pdf")] {
            assert_eq!(staging.openable(&path).unwrap_err().code, "not_found");
        }
    }

    #[test]
    fn every_file_that_core_changes_can_be_opened() {
        let kinds = include_str!("../../../DarLLM_Core/app/core/file_types.py");
        for list in ["IMAGE_EXTENSIONS = frozenset({", "RECORDINGS = frozenset({"] {
            let (list, _) = kinds.split_once(list).unwrap().1.split_once("})").unwrap();
            let names: Vec<&str> = list.split('"').filter_map(|part| part.strip_prefix('.')).collect();
            assert!(names.len() > 5);
            for name in names {
                assert!(SAFE_TO_OPEN.contains(&name), "{name}");
            }
        }
    }
}
