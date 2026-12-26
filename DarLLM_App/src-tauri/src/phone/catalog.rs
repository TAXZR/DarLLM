//! The models that DarLLM offers for a phone, which of them suit it, and where they are kept.

use std::fs;
use std::io::Read;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};

use super::device::Power;
use super::gguf;
use super::store::write_whole;
use crate::error::ApiResult;

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Model {
    /// Also the name of its folder: small letters, digits, dots and dashes.
    pub id: String,
    pub name: String,
    pub maker: String,
    pub about: String,
    pub license: String,
    pub license_url: String,
    /// What it takes while it answers, with the context that the phone uses. Gemma's big
    /// lookup tables count half: Android can drop them from memory and read them again.
    pub memory: u64,
    /// The weights that one word needs. Smaller than the file for some kinds of models.
    pub active: u64,
    pub url: String,
    pub size: u64,
    pub sha256: String,
}

impl Model {
    pub fn model_id(&self) -> String {
        format!("gguf:{}/{}", self.id, self.name)
    }
}

/// The models we asked questions ourselves, best first.
pub fn tested() -> Vec<Model> {
    serde_json::from_str(include_str!("phone_catalog.json")).expect("the built-in list of models is valid")
}

const GB: u64 = 1_000_000_000;
// Every word needs all the active weights once. In words a second:
const FAST: u64 = 8;
const SLOWEST: u64 = 4;

/// The most memory that a model may take. Android and the open apps need the rest,
/// and Android closes an app that takes more than its share.
pub fn room(ram: u64) -> u64 {
    (ram * 6 / 10).saturating_sub(3 * GB / 10)
}

/// Whether the model would be fast, or None when the phone is too small or too slow for it.
pub fn fit(model: &Model, phone: Power) -> Option<bool> {
    let words = phone.rate / model.active.max(1);
    (model.memory <= room(phone.ram) && words >= SLOWEST).then_some(words >= FAST)
}

/// The one to suggest: the best that is fast, or else the quickest.
pub fn best(models: &[Model], phone: Power) -> Option<String> {
    let suited = || models.iter().filter(|m| fit(m, phone).is_some());
    let fast = suited().find(|m| fit(m, phone) == Some(true));
    fast.or_else(|| suited().min_by_key(|m| m.active)).map(|m| m.id.clone())
}

/// The folder with the models: `<id>/model.json` says what `<id>/<name>.gguf` is.
#[derive(Clone)]
pub struct Shelf {
    root: PathBuf,
}

impl Shelf {
    pub fn new(root: PathBuf) -> Self {
        Self { root }
    }

    pub fn path(&self, model: &Model) -> PathBuf {
        self.root.join(&model.id).join(format!("{}.gguf", model.name))
    }

    /// Where a download is until it is whole and checked.
    pub fn part(&self, model: &Model) -> PathBuf {
        self.root.join(&model.id).join(format!("{}.gguf.part", model.name))
    }

    /// Keeps what the model is, so that a download goes on after a restart.
    pub fn begin(&self, model: &Model) -> ApiResult<()> {
        let folder = self.root.join(&model.id);
        fs::create_dir_all(&folder)?;
        Ok(write_whole(&folder.join("model.json"), &serde_json::to_vec_pretty(model)?)?)
    }

    /// Every model that a download was begun for.
    pub fn known(&self) -> Vec<Model> {
        let Ok(folders) = fs::read_dir(&self.root) else { return Vec::new() };
        let mut found: Vec<Model> = folders
            .flatten()
            .filter_map(|folder| {
                let model: Model = serde_json::from_slice(&fs::read(folder.path().join("model.json")).ok()?).ok()?;
                (folder.file_name().to_str() == Some(model.id.as_str())).then_some(model)
            })
            .collect();
        found.sort_by(|a, b| a.name.cmp(&b.name));
        found
    }

    pub fn is_installed(&self, model: &Model) -> bool {
        self.path(model).is_file()
    }

    /// How many parameters the model has, counted in its own file.
    pub fn parameters(&self, model: &Model) -> Option<u64> {
        // The list of tensors comes after the vocabulary, which can take many megabytes.
        let mut start = Vec::new();
        fs::File::open(self.path(model)).ok()?.take(64 << 20).read_to_end(&mut start).ok()?;
        gguf::parameters(&start)
    }

    pub fn installed(&self) -> Vec<Model> {
        self.known().into_iter().filter(|m| self.is_installed(m)).collect()
    }

    pub fn downloaded(&self, model: &Model) -> u64 {
        [self.path(model), self.part(model)].iter().find_map(|p| fs::metadata(p).ok()).map_or(0, |m| m.len())
    }

    pub fn remove(&self, model: &Model) -> ApiResult<()> {
        match fs::remove_dir_all(self.root.join(&model.id)) {
            Err(error) if error.kind() != std::io::ErrorKind::NotFound => Err(error.into()),
            _ => Ok(()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_list_is_usable() {
        let models = tested();
        assert_eq!(models.len(), 5);
        for m in &models {
            assert!(m.url.starts_with("https://huggingface.co/") && m.sha256.len() == 64 && m.memory > m.active);
            assert!(m.id.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || ".-".contains(c)));
        }
    }

    #[test]
    fn each_size_of_phone_gets_something_that_suits_it() {
        // What Android reports is less than what is on the box.
        let suggested = |ram: f64, rate: f64| best(&tested(), Power { ram: (ram * 1e9) as u64, rate: (rate * 1e9) as u64 });
        let usual = super::super::device::USUAL_RATE as f64 / 1e9;
        assert_eq!(suggested(1.9, usual), None);
        assert_eq!(suggested(3.8, usual).as_deref(), Some("qwen3.5-0.8b"));
        assert_eq!(suggested(5.7, usual).as_deref(), Some("qwen3.5-2b"));
        assert_eq!(suggested(7.7, usual).as_deref(), Some("gemma-4-e2b"));
        assert_eq!(suggested(15.5, usual).as_deref(), Some("gemma-4-e2b"));
        // The same memory with a strong and a weak processor.
        assert_eq!(suggested(11.5, 28.0).as_deref(), Some("gemma-4-e4b"));
        assert_eq!(suggested(11.5, 5.0).as_deref(), Some("qwen3.5-0.8b"));
        assert_eq!(suggested(7.7, 50.0).as_deref(), Some("qwen3.5-4b"));
        assert_eq!(suggested(7.7, 1.0), None);
    }
}
