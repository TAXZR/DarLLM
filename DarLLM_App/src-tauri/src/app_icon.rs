//! The app's icon in the colour that the user chose. The one inside the program stays as it was
//! built, so the window and the shortcuts are pointed at a file of the chosen colour instead.

use std::fs;
use std::path::{Path, PathBuf};

use crate::error::{ApiError, ApiResult};

/// Made by scripts/icons.py from src/logo.json.
const ICONS: [(&str, &[u8]); 6] = [
    ("charcoal", include_bytes!("../icons/colours/charcoal.ico")),
    ("night", include_bytes!("../icons/colours/night.ico")),
    ("palm", include_bytes!("../icons/colours/palm.ico")),
    ("lavender", include_bytes!("../icons/colours/lavender.ico")),
    ("snow", include_bytes!("../icons/colours/snow.ico")),
    ("cloud", include_bytes!("../icons/colours/cloud.ico")),
];
/// The one inside the program.
const FIRST: &str = "night";

fn folder(data: &Path) -> PathBuf {
    data.join("icon")
}

/// The choice, or nothing when the user never made one.
fn chosen(data: &Path) -> Option<&'static str> {
    let saved = fs::read_to_string(folder(data).join("chosen.txt")).ok()?;
    ICONS.iter().map(|(name, _)| *name).find(|name| *name == saved.trim())
}

pub fn current(data: &Path) -> &'static str {
    chosen(data).unwrap_or(FIRST)
}

/// Takes effect with `show`, at the next start.
pub fn choose(data: &Path, colour: &str) -> ApiResult<()> {
    let (name, icon) = ICONS
        .iter()
        .find(|(name, _)| *name == colour)
        .ok_or_else(|| ApiError::new("forbidden", format!("{colour} is not a colour of the icon.")))?;
    let folder = folder(data);
    fs::create_dir_all(&folder)
        .and_then(|()| fs::write(folder.join(format!("{name}.ico")), icon))
        .and_then(|()| fs::write(folder.join("chosen.txt"), name))
        .map_err(|e| ApiError::new("file_failed", format!("{}: {e}", folder.display())))
}

/// Without it the app keeps the icon it was built with, so nothing here is an error for the user.
#[cfg(windows)]
pub fn show(window: &tauri::WebviewWindow, data: &Path) {
    let Some(name) = chosen(data) else { return };
    let icons = folder(data);
    let icon = icons.join(format!("{name}.ico"));
    if let Ok(handle) = window.hwnd() {
        let _ = shell::on_window(handle, &icon);
    }
    // The shell can be slow, and the window must not wait for it.
    std::thread::spawn(move || {
        let _ = shell::on_shortcuts(&icons, &icon);
    });
}

#[cfg(windows)]
mod shell {
    use std::ffi::OsString;
    use std::fs;
    use std::os::windows::ffi::OsStringExt;
    use std::path::{Path, PathBuf};

    use windows::core::{Interface, Result, GUID, HSTRING};
    use windows::Win32::Foundation::{HWND, LPARAM, WPARAM};
    use windows::Win32::System::Com::{
        CoCreateInstance, CoInitializeEx, CoTaskMemFree, IPersistFile, CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED, STGM_READWRITE,
    };
    use windows::Win32::UI::HiDpi::{GetDpiForWindow, GetSystemMetricsForDpi};
    use windows::Win32::UI::Shell::{
        FOLDERID_Desktop, FOLDERID_Programs, FOLDERID_RoamingAppData, IShellLinkW, SHChangeNotify, SHGetKnownFolderPath, ShellLink,
        KF_FLAG_DEFAULT, SHCNE_UPDATEITEM, SHCNF_PATHW,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        LoadImageW, SendMessageW, ICON_BIG, ICON_SMALL, IMAGE_ICON, LR_LOADFROMFILE, SM_CXICON, SM_CXSMICON, WM_SETICON,
    };

    /// The title bar shows the small one and the taskbar the big one. Tauri's own `set_icon` changes only the small one.
    pub fn on_window(window: HWND, icon: &Path) -> Result<()> {
        let file = HSTRING::from(icon);
        for (kind, metric) in [(ICON_SMALL, SM_CXSMICON), (ICON_BIG, SM_CXICON)] {
            unsafe {
                let size = GetSystemMetricsForDpi(metric, GetDpiForWindow(window));
                let handle = LoadImageW(None, &file, IMAGE_ICON, size, size, LR_LOADFROMFILE)?;
                SendMessageW(window, WM_SETICON, Some(WPARAM(kind as usize)), Some(LPARAM(handle.0 as isize)));
            }
        }
        Ok(())
    }

    fn known(id: &GUID) -> Result<PathBuf> {
        unsafe {
            let raw = SHGetKnownFolderPath(id, KF_FLAG_DEFAULT, None)?;
            let path = PathBuf::from(OsString::from_wide(raw.as_wide()));
            CoTaskMemFree(Some(raw.0 as *const _));
            Ok(path)
        }
    }

    /// The user's own shortcuts to this program: on the desktop, in the Start menu and on the taskbar.
    pub fn on_shortcuts(icons: &Path, icon: &Path) -> Result<()> {
        unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED).ok()? };
        let programs = programs();
        let pinned = known(&FOLDERID_RoamingAppData)?.join(r"Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar");
        for folder in [known(&FOLDERID_Desktop)?, known(&FOLDERID_Programs)?, pinned] {
            for file in fs::read_dir(folder).into_iter().flatten().flatten() {
                let file = file.path();
                if file.extension().is_some_and(|kind| kind.eq_ignore_ascii_case("lnk")) {
                    // One that cannot be changed must not keep the others from it.
                    let _ = on_shortcut(&file, &programs, icons, icon);
                }
            }
        }
        Ok(())
    }

    /// This program, and the file that starts it in a copy run from the project.
    fn programs() -> Vec<PathBuf> {
        let Ok(exe) = std::env::current_exe() else { return Vec::new() };
        let starter = exe.ancestors().map(|folder| folder.join("Start DarLLM.bat")).find(|file| file.is_file());
        [Some(exe), starter].into_iter().flatten().filter_map(|file| dunce::canonicalize(file).ok()).collect()
    }

    pub fn on_shortcut(file: &Path, programs: &[PathBuf], icons: &Path, icon: &Path) -> Result<()> {
        unsafe {
            let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER)?;
            let stored: IPersistFile = link.cast()?;
            stored.Load(&HSTRING::from(file), STGM_READWRITE)?;
            let mut text = [0u16; 1024];
            link.GetPath(&mut text, std::ptr::null_mut(), 0)?;
            let Ok(target) = dunce::canonicalize(path(&text)) else { return Ok(()) };
            if !programs.contains(&target) {
                return Ok(());
            }
            let mut index = 0;
            text.fill(0);
            link.GetIconLocation(&mut text, &mut index)?;
            let now = path(&text);
            // An icon that the user gave it stays.
            let own = now.as_os_str().is_empty() || now.starts_with(icons) || dunce::canonicalize(&now).is_ok_and(|now| programs.contains(&now));
            if !own || now == icon {
                return Ok(());
            }
            link.SetIconLocation(&HSTRING::from(icon), 0)?;
            stored.Save(&HSTRING::from(file), true)?;
            SHChangeNotify(SHCNE_UPDATEITEM, SHCNF_PATHW, Some(HSTRING::from(file).as_ptr() as *const _), None);
        }
        Ok(())
    }

    fn path(text: &[u16]) -> PathBuf {
        let end = text.iter().position(|unit| *unit == 0).unwrap_or(text.len());
        PathBuf::from(OsString::from_wide(&text[..end]))
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        fn icon_of(file: &Path) -> PathBuf {
            unsafe {
                let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER).unwrap();
                link.cast::<IPersistFile>().unwrap().Load(&HSTRING::from(file), STGM_READWRITE).unwrap();
                let (mut text, mut index) = ([0u16; 1024], 0);
                link.GetIconLocation(&mut text, &mut index).unwrap();
                path(&text)
            }
        }

        fn shortcut(file: &Path, target: &Path, icon: Option<&Path>) {
            unsafe {
                let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER).unwrap();
                link.SetPath(&HSTRING::from(target)).unwrap();
                if let Some(icon) = icon {
                    link.SetIconLocation(&HSTRING::from(icon), 0).unwrap();
                }
                link.cast::<IPersistFile>().unwrap().Save(&HSTRING::from(file), true).unwrap();
            }
        }

        #[test]
        fn only_our_shortcuts_change_and_not_an_icon_the_user_gave() {
            unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED).unwrap() };
            let dir = tempfile::tempdir().unwrap();
            let root = dunce::canonicalize(dir.path()).unwrap();
            let (exe, other, own) = (root.join("DarLLM.exe"), root.join("other.exe"), root.join("own.ico"));
            for file in [&exe, &other, &own] {
                fs::write(file, "").unwrap();
            }
            let icons = root.join("icon");
            let (palm, snow) = (icons.join("palm.ico"), icons.join("snow.ico"));
            let named = |name: &str| root.join(name);
            shortcut(&named("ours.lnk"), &exe, None);
            shortcut(&named("theirs.lnk"), &other, None);
            shortcut(&named("special.lnk"), &exe, Some(&own));
            for icon in [&palm, &snow] {
                for name in ["ours.lnk", "theirs.lnk", "special.lnk"] {
                    on_shortcut(&named(name), std::slice::from_ref(&exe), &icons, icon).unwrap();
                }
                assert_eq!(&icon_of(&named("ours.lnk")), icon);
            }
            assert_eq!(icon_of(&named("theirs.lnk")), PathBuf::new());
            assert_eq!(icon_of(&named("special.lnk")), own);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_choice_is_kept_and_nothing_else_is_accepted() {
        let dir = tempfile::tempdir().unwrap();
        assert_eq!(chosen(dir.path()), None);
        assert_eq!(current(dir.path()), "night");
        choose(dir.path(), "palm").unwrap();
        assert_eq!(current(dir.path()), "palm");
        assert!(folder(dir.path()).join("palm.ico").is_file());
        assert_eq!(choose(dir.path(), "../palm").unwrap_err().code, "forbidden");
        assert_eq!(current(dir.path()), "palm");
        fs::write(folder(dir.path()).join("chosen.txt"), "broken").unwrap();
        assert_eq!(current(dir.path()), "night");
    }

    #[test]
    fn the_page_and_the_icons_agree_on_the_colours() {
        let logo: serde_json::Value = serde_json::from_str(include_str!("../../src/logo.json")).unwrap();
        let mut page: Vec<&str> = logo["colours"].as_object().unwrap().keys().map(String::as_str).collect();
        let mut here = ICONS.map(|(name, _)| name).to_vec();
        page.sort();
        here.sort();
        assert_eq!(page, here);
        // The phone has them in three places of its own.
        let android = "gen/android/app/src/main";
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join(android);
        let manifest = fs::read_to_string(root.join("AndroidManifest.xml")).unwrap();
        for name in here.into_iter().filter(|name| *name != FIRST) {
            assert!(manifest.contains(&format!("android:name=\".icon_{name}\"")), "{name}");
            assert!(manifest.contains(&format!("@mipmap/ic_launcher_{name}\"")), "{name}");
        }
    }
}
