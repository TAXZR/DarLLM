//! What the page stored just before a restart. The browser part of the system writes localStorage
//! to the disk seconds later, so without this the new colour and the unsent text could be lost.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use crate::error::{ApiError, ApiResult};

pub type Kept = BTreeMap<String, String>;

fn file(data: &Path) -> PathBuf {
    data.join("restart.json")
}

pub fn keep(data: &Path, kept: &Kept) -> ApiResult<()> {
    let text = serde_json::to_string(kept).map_err(|e| ApiError::new("file_failed", e.to_string()))?;
    fs::create_dir_all(data).and_then(|()| fs::write(file(data), text)).map_err(|e| ApiError::new("file_failed", e.to_string()))
}

/// A script that puts it back before the page runs. Only once: the file is gone after this, and
/// the name of the window tells a page that is loaded again that it was done.
pub fn give_back(data: &Path) -> Option<String> {
    let text = fs::read_to_string(file(data)).ok()?;
    let _ = fs::remove_file(file(data));
    let kept: Kept = serde_json::from_str(&text).ok()?;
    // On some phones the script becomes a part of the page, where "</script>" would end it.
    let kept = serde_json::to_string(&kept).ok()?.replace('<', "\\u003c");
    Some(format!(
        "if (window.name !== 'kept') try {{ for (const [key, value] of Object.entries({kept})) localStorage.setItem(key, value); window.name = 'kept' }} catch {{}}"
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn it_comes_back_once() {
        let dir = tempfile::tempdir().unwrap();
        assert_eq!(give_back(dir.path()), None);
        let kept = Kept::from([("theme".into(), "palm".into()), ("draft".into(), "\"هلا\"\n</script>".into())]);
        keep(dir.path(), &kept).unwrap();
        let script = give_back(dir.path()).unwrap();
        assert!(script.contains(r#"{"draft":"\"هلا\"\n\u003c/script>","theme":"palm"}"#), "{script}");
        assert_eq!(give_back(dir.path()), None);
    }
}
