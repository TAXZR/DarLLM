//! Finds Core, Python and the user's data.
//!
//! The installed program has its own Python beside it and keeps the user's data
//! apart from its files, so an update or a removal never touches them.

use std::env;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use crate::error::{ApiError, ApiResult};

#[derive(Debug, Clone)]
pub struct Profile {
    pub core_root: PathBuf,
    pub python: PathBuf,
    pub data_dir: PathBuf,
    /// Set only when installed: the user's home for data, models and the window's own files.
    pub installed_home: Option<PathBuf>,
}

pub fn random_hex(bytes: usize) -> String {
    let mut raw = vec![0u8; bytes];
    getrandom::fill(&mut raw).expect("the system random source is unavailable");
    hex(&raw)
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn from_env(name: &str) -> Option<PathBuf> {
    env::var_os(name).filter(|v| !v.is_empty()).map(PathBuf::from)
}

fn python_in(project: &Path) -> PathBuf {
    if cfg!(windows) {
        project.join(".venv").join("Scripts").join("python.exe")
    } else {
        project.join(".venv").join("bin").join("python")
    }
}

/// The project folder is the nearest parent of the program that holds DarLLM_Core.
fn project_above(start: &Path) -> Option<PathBuf> {
    start
        .ancestors()
        .find(|dir| dir.join("DarLLM_Core").join("app").join("main.py").is_file())
        .map(Path::to_path_buf)
}

/// The folder of the program, if installer/DarLLM.nsi put it there.
fn installed_in(exe: &Path) -> Option<PathBuf> {
    let folder = exe.parent()?;
    folder.join("Python").join("python.exe").is_file().then(|| folder.to_path_buf())
}

/// home.txt beside the program names another folder for data and models, also from there ("..").
/// Without it they are in AppData. The setup leaves it alone. A folder that is gone is an error,
/// because starting with an empty one would look as if the conversations were lost.
fn chosen_home(folder: &Path) -> ApiResult<Option<PathBuf>> {
    match fs::read_to_string(folder.join("home.txt")) {
        Ok(text) => full(&folder.join(text.trim_start_matches('\u{feff}').trim())).map(Some),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error.into()),
    }
}

fn full(path: &Path) -> ApiResult<PathBuf> {
    dunce::canonicalize(path).map_err(|e| ApiError::new("file_failed", format!("{}: {e}", path.display())))
}

fn create(path: &Path) -> ApiResult<()> {
    fs::create_dir_all(path).map_err(|e| ApiError::new("file_failed", e.to_string()))
}

impl Profile {
    pub fn locate() -> ApiResult<Self> {
        let exe = env::current_exe().map_err(|e| ApiError::down(e.to_string()))?;
        if let Some(folder) = installed_in(&exe) {
            let local = from_env("LOCALAPPDATA").ok_or_else(|| ApiError::new("file_failed", "LOCALAPPDATA is not set."))?;
            let home = chosen_home(&folder)?.unwrap_or_else(|| local.join("DarLLM"));
            return Self::installed(&folder, home, from_env("DARLLM_DATA_DIR"));
        }
        let project = project_above(&exe);
        let core_root = from_env("DARLLM_CORE_ROOT")
            .or_else(|| project.as_ref().map(|p| p.join("DarLLM_Core")))
            .ok_or_else(|| ApiError::new("core_missing", "DarLLM_Core was not found above this program."))?;
        let python = from_env("DARLLM_PYTHON")
            .or_else(|| core_root.parent().map(python_in))
            .filter(|p| p.is_file())
            .ok_or_else(|| ApiError::new("python_missing", "Python was not found in the .venv folder of the project."))?;
        let home = env::home_dir().unwrap_or_default();
        let app_data = from_env("APPDATA").unwrap_or_else(|| home.join(".local").join("share"));
        let data_dir = from_env("DARLLM_DATA_DIR")
            .or_else(|| project.map(|p| p.join("Data")))
            .unwrap_or_else(|| app_data.join("DarLLM").join("data"));
        create(&data_dir)?;
        Ok(Self {
            core_root: full(&core_root)?,
            // Not canonicalized: resolving the link would leave the virtual environment.
            python,
            data_dir: full(&data_dir)?,
            installed_home: None,
        })
    }

    fn installed(folder: &Path, home: PathBuf, data_dir: Option<PathBuf>) -> ApiResult<Self> {
        let core_root = folder.join("DarLLM_Core");
        if !core_root.join("app").join("main.py").is_file() {
            return Err(ApiError::new("core_missing", "DarLLM_Core was not found beside this program."));
        }
        let data_dir = data_dir.unwrap_or_else(|| home.join("Data"));
        create(&home)?;
        create(&data_dir)?;
        Ok(Self {
            core_root: full(&core_root)?,
            python: full(&folder.join("Python").join("python.exe"))?,
            data_dir: full(&data_dir)?,
            installed_home: Some(home),
        })
    }

    /// Where Core keeps what the user downloads, by the setting it reads. An update replaces
    /// the program's folder, so none of it may be there. A copy run from the project sets
    /// nothing: Core finds the folders beside it.
    pub fn user_places(&self) -> Vec<(&'static str, PathBuf)> {
        let Some(home) = &self.installed_home else { return Vec::new() };
        [("DARLLM_MODELS_DIR", home.join("Models").join("gguf")), ("DARLLM_DOWNLOADED_ENGINES_DIR", home.join("Engines"))]
            .into_iter()
            .map(|(name, place)| (name, from_env(name).unwrap_or(place)))
            .collect()
    }

    /// The window's own files, apart from those of a copy run from the project.
    pub fn window_dir(&self) -> Option<PathBuf> {
        Some(self.installed_home.as_ref()?.join("Window"))
    }

    /// Where the setup of a newer version goes. Only an installed copy can be updated by one.
    pub fn update_dir(&self) -> Option<PathBuf> {
        Some(self.installed_home.as_ref()?.join("Updates"))
    }

    pub fn attachments_dir(&self) -> PathBuf {
        self.data_dir.join("data").join("workspace").join("attachments")
    }

    /// Core writes here why it could not start.
    pub fn log_file(&self) -> PathBuf {
        self.data_dir.join("logs").join("darllm.log")
    }

    /// Core lets a session open only its own conversations, so the identity is kept
    /// beside them: moving the project keeps them visible.
    pub fn session_id(&self) -> ApiResult<String> {
        if let Ok(explicit) = env::var("DARLLM_CORE_SESSION_ID") {
            let explicit = explicit.trim().to_string();
            if !explicit.is_empty() {
                return valid_session(explicit);
            }
        }
        let path = self.data_dir.join("ui_session.json");
        let failed = |e: std::io::Error| ApiError::new("file_failed", format!("{}: {e}", path.display()));
        if path.exists() && read_identity(&path)?.is_none() {
            // Put aside and not deleted. The conversations themselves say who owns them.
            fs::rename(&path, self.data_dir.join(format!("ui_session.damaged-{}.json", random_hex(4)))).map_err(failed)?;
        }
        if !path.exists() {
            let id = self.main_owner().unwrap_or_else(|| random_hex(24));
            let temporary = self.data_dir.join(format!(".ui_session.{}.tmp", random_hex(16)));
            let mut file = fs::File::create(&temporary).map_err(failed)?;
            file.write_all(json!({ "session_id": id }).to_string().as_bytes()).map_err(failed)?;
            file.sync_all().map_err(failed)?; // So that a power cut cannot leave the name without the content.
            drop(file);
            // Publish a complete file without replacing another launch's identity.
            let mut published = fs::hard_link(&temporary, &path);
            if published.is_err() && !path.exists() {
                // Some drives, such as exFAT ones, have no hard links.
                published = fs::rename(&temporary, &path);
            }
            let _ = fs::remove_file(&temporary);
            if !path.exists() {
                published.map_err(failed)?;
            }
        }
        read_identity(&path)?.ok_or_else(|| ApiError::new("identity_damaged", path.display().to_string()))
    }

    /// The identity that owns most conversations here, by the list that Core keeps, or its second copy.
    fn main_owner(&self) -> Option<String> {
        let folder = self.data_dir.join("data");
        let owners: Value = ["session_ownership.json", "session_ownership.copy.json"]
            .iter()
            .filter_map(|name| fs::read(folder.join(name)).ok())
            .find_map(|raw| serde_json::from_slice(&raw).ok())?;
        let count = |ids: &Value| ids.as_array().map_or(0, Vec::len);
        let (id, _) = owners.as_object()?.iter().filter(|(_, ids)| count(ids) > 0).max_by_key(|(_, ids)| count(ids))?;
        valid_session(id.clone()).ok()
    }
}

/// None for a damaged file. One that cannot be read now is an error, because it may be whole.
fn read_identity(path: &Path) -> ApiResult<Option<String>> {
    let raw = fs::read(path).map_err(|e| ApiError::new("file_failed", format!("{}: {e}", path.display())))?;
    let id = serde_json::from_slice::<Value>(&raw).ok().and_then(|v| v["session_id"].as_str().map(str::to_string));
    Ok(id.and_then(|id| valid_session(id).ok()))
}

fn valid_session(id: String) -> ApiResult<String> {
    if id.is_empty() || id.trim() != id || id.chars().count() > 128 {
        return Err(ApiError::new("identity_damaged", "The saved session identifier is not valid."));
    }
    Ok(id)
}

#[cfg(test)]
pub mod tests {
    use super::*;

    pub fn any_profile(root: &Path) -> Profile {
        fs::create_dir_all(root.join("data")).unwrap();
        Profile {
            core_root: root.join("core"),
            python: PathBuf::new(),
            data_dir: root.join("data"),
            installed_home: None,
        }
    }

    #[test]
    fn session_is_stable_and_separate_for_each_data_folder() {
        let dir = tempfile::tempdir().unwrap();
        let one = any_profile(dir.path());
        let mut two = one.clone();
        two.data_dir = dir.path().join("other");
        fs::create_dir(&two.data_dir).unwrap();
        let id = one.session_id().unwrap();
        assert_eq!(one.session_id().unwrap(), id);
        assert_ne!(two.session_id().unwrap(), id);
    }

    #[test]
    fn a_damaged_or_lost_identity_comes_back_from_the_conversations() {
        let dir = tempfile::tempdir().unwrap();
        let one = any_profile(dir.path());
        let first = one.session_id().unwrap();
        let file = dir.path().join("data/ui_session.json");
        fs::write(&file, "broken").unwrap();
        // Nobody owns a conversation yet, so any new one will do.
        let second = one.session_id().unwrap();
        assert_ne!(second, first);
        let list = dir.path().join("data/data/session_ownership.json");
        fs::create_dir_all(list.parent().unwrap()).unwrap();
        fs::write(&list, r#"{"other":["1"],"mine":["2","3"],"nobody":[]}"#).unwrap();
        assert_eq!(one.session_id().unwrap(), second); // A good one stays, whatever the list says.
        for damage in [Some(""), Some("\0\0"), Some(r#"{"session_id":" "}"#), None] {
            match damage {
                Some(text) => fs::write(&file, text).unwrap(),
                None => fs::remove_file(&file).unwrap(),
            }
            assert_eq!(one.session_id().unwrap(), "mine");
            assert_eq!(one.session_id().unwrap(), "mine");
        }
        fs::rename(&list, list.with_file_name("session_ownership.copy.json")).unwrap();
        fs::write(&list, "\0").unwrap();
        fs::remove_file(&file).unwrap();
        assert_eq!(one.session_id().unwrap(), "mine");
        let kept = fs::read_dir(dir.path().join("data")).unwrap().flatten();
        assert_eq!(kept.filter(|f| f.file_name().to_string_lossy().contains("damaged-")).count(), 4);
    }

    #[test]
    fn moving_the_project_keeps_the_identity() {
        let dir = tempfile::tempdir().unwrap();
        let old = any_profile(&dir.path().join("old"));
        let id = old.session_id().unwrap();
        fs::rename(dir.path().join("old"), dir.path().join("new")).unwrap();
        assert_eq!(any_profile(&dir.path().join("new")).session_id().unwrap(), id);
    }

    #[test]
    fn the_installed_program_keeps_user_files_apart_from_its_own() {
        let dir = tempfile::tempdir().unwrap();
        let root = full(dir.path()).unwrap();
        let program = root.join("Programs/DarLLM");
        let exe = program.join("DarLLM.exe");
        assert!(installed_in(&exe).is_none());
        fs::create_dir_all(program.join("Python")).unwrap();
        fs::write(program.join("Python/python.exe"), "").unwrap();
        assert_eq!(installed_in(&exe).unwrap(), program);
        let home = root.join("DarLLM");
        assert_eq!(Profile::installed(&program, home.clone(), None).unwrap_err().code, "core_missing");
        fs::create_dir_all(program.join("DarLLM_Core/app")).unwrap();
        fs::write(program.join("DarLLM_Core/app/main.py"), "").unwrap();
        let one = Profile::installed(&program, home.clone(), None).unwrap();
        let mut places = vec![one.data_dir.clone(), one.window_dir().unwrap(), one.update_dir().unwrap()];
        places.extend(one.user_places().into_iter().map(|(_, place)| place));
        for place in places {
            assert!(place.starts_with(&home) && !place.starts_with(&program));
        }
        assert!(one.session_id().is_ok());
    }

    #[test]
    fn an_installed_program_can_use_the_data_of_a_project() {
        let dir = tempfile::tempdir().unwrap();
        let project = full(dir.path()).unwrap();
        let program = project.join("DarLLM");
        fs::create_dir(&program).unwrap();
        assert_eq!(chosen_home(&program).unwrap(), None);
        fs::write(program.join("home.txt"), "\u{feff}..\r\n").unwrap();
        assert_eq!(chosen_home(&program).unwrap().unwrap(), project);
        fs::write(program.join("home.txt"), "../gone").unwrap();
        assert_eq!(chosen_home(&program).unwrap_err().code, "file_failed");
    }

    #[test]
    fn project_is_found_from_a_nested_program() {
        let dir = tempfile::tempdir().unwrap();
        fs::create_dir_all(dir.path().join("DarLLM_Core/app")).unwrap();
        fs::write(dir.path().join("DarLLM_Core/app/main.py"), "").unwrap();
        let exe = dir.path().join("DarLLM_App/bin/DarLLM.exe");
        assert_eq!(project_above(&exe).unwrap(), dir.path());
        assert!(project_above(Path::new("/nowhere/app")).is_none());
    }
}
