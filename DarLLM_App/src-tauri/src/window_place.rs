//! Where the window was when it closed, so that it opens there again: on the same screen, with the
//! same size. The position is what matters most to someone who keeps a screen free.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use windows::Win32::Foundation::{HWND, RECT};
use windows::Win32::Graphics::Gdi::{GetMonitorInfoW, MonitorFromRect, MonitorFromWindow, HMONITOR, MONITORINFO, MONITOR_DEFAULTTONEAREST, MONITOR_DEFAULTTONULL};
use windows::Win32::UI::WindowsAndMessaging::{
    GetWindowPlacement, GetWindowRect, IsIconic, IsWindowVisible, IsZoomed, SetWindowPos, SWP_NOACTIVATE, SWP_NOZORDER, WINDOWPLACEMENT,
};

/// Windows draws a window's border outside what is seen, so one that touches the edge is a little over it.
const BORDER: i32 = 16;

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
struct Place {
    left: i32,
    top: i32,
    width: i32,
    height: i32,
    maximized: bool,
}

impl Place {
    fn new(rect: RECT, maximized: bool) -> Self {
        Self { left: rect.left, top: rect.top, width: rect.right - rect.left, height: rect.bottom - rect.top, maximized }
    }

    fn rect(&self) -> RECT {
        RECT { left: self.left, top: self.top, right: self.left + self.width, bottom: self.top + self.height }
    }

    /// The whole window in this part of a screen. It moves and shrinks only as far as it must.
    fn inside(self, area: RECT) -> Self {
        let fit = |start: i32, size: i32, from: i32, to: i32| {
            let (from, to) = (from - BORDER, to + BORDER);
            let size = size.min(to - from);
            (start.clamp(from, to - size), size)
        };
        let (left, width) = fit(self.left, self.width, area.left, area.right);
        let (top, height) = fit(self.top, self.height, area.top, area.bottom);
        Self { left, top, width, height, ..self }
    }
}

/// A screen without the taskbar.
fn area(screen: HMONITOR) -> Option<RECT> {
    let mut info = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
    unsafe { GetMonitorInfoW(screen, &mut info) }.as_bool().then_some(info.rcWork)
}

/// Nothing while the window is hidden or minimized, because then it is nowhere.
fn look(window: HWND) -> Option<Place> {
    unsafe {
        if !IsWindowVisible(window).as_bool() || IsIconic(window).as_bool() {
            return None;
        }
        if !IsZoomed(window).as_bool() {
            let mut rect = RECT::default();
            GetWindowRect(window, &mut rect).ok()?;
            return Some(Place::new(rect, false));
        }
        let mut normal = WINDOWPLACEMENT { length: size_of::<WINDOWPLACEMENT>() as u32, ..Default::default() };
        GetWindowPlacement(window, &mut normal).ok()?;
        // Its normal place may still be on the screen that it was dragged from.
        let screen = area(MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST))?;
        Some(Place::new(normal.rcNormalPosition, true).inside(screen))
    }
}

/// False when the screen is not there any more, and the window stays where it was made.
fn put(window: HWND, place: Place) -> bool {
    let Some(screen) = area(unsafe { MonitorFromRect(&place.rect(), MONITOR_DEFAULTTONULL) }) else {
        return false;
    };
    let Place { left, top, width, height, .. } = place.inside(screen);
    // Twice: a screen with another scale changes the size of a window that comes to it.
    (0..2).all(|_| unsafe { SetWindowPos(window, None, left, top, width, height, SWP_NOZORDER | SWP_NOACTIVATE) }.is_ok())
}

pub struct WindowPlace {
    file: Option<PathBuf>,
    last: Mutex<Option<Place>>,
    /// The window opens maximized once it has something to show.
    maximize: Mutex<bool>,
}

impl WindowPlace {
    pub fn new(data: Option<&Path>) -> Self {
        Self { file: data.map(|data| data.join("window.json")), last: Mutex::default(), maximize: Mutex::default() }
    }

    /// Before the window is shown.
    pub fn restore(&self, window: HWND) {
        let saved = self.file.as_ref().and_then(|file| fs::read_to_string(file).ok());
        // A file that cannot be read is as good as none: the window opens in the middle.
        let Some(place) = saved.and_then(|text| serde_json::from_str::<Place>(&text).ok()) else { return };
        if place.width > 0 && place.height > 0 && put(window, place) {
            *self.maximize.lock().unwrap() = place.maximized;
        }
    }

    /// Whether to maximize it now. True once at most.
    pub fn take_maximize(&self) -> bool {
        std::mem::take(&mut self.maximize.lock().unwrap())
    }

    /// The window moved, or changed its size.
    pub fn moved(&self, window: HWND) {
        if let Some(place) = look(window) {
            *self.last.lock().unwrap() = Some(place);
        }
    }

    /// Not worth an error: at worst the window opens where it did the time before.
    pub fn save(&self, window: HWND) {
        self.moved(window);
        if let (Some(file), Some(place)) = (&self.file, *self.last.lock().unwrap()) {
            let _ = serde_json::to_string(&place).map(|text| fs::write(file, text));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::core::w;
    use windows::Win32::UI::WindowsAndMessaging::{CreateWindowExW, DestroyWindow, ShowWindow, SW_HIDE, SW_MAXIMIZE, SW_MINIMIZE, SW_SHOWNOACTIVATE, WS_OVERLAPPEDWINDOW};

    const LG: RECT = RECT { left: 2560, top: 0, right: 5120, bottom: 1400 };

    fn at(left: i32, top: i32, width: i32, height: i32) -> Place {
        Place { left, top, width, height, maximized: false }
    }

    #[test]
    fn a_window_comes_whole_into_its_screen_and_moves_no_more_than_it_must() {
        assert_eq!(at(3000, 200, 1180, 780).inside(LG), at(3000, 200, 1180, 780));
        // Against the edge, with its border over it.
        assert_eq!(at(2553, 0, 1294, 1407).inside(LG), at(2553, 0, 1294, 1407));
        assert_eq!(at(4900, 1300, 1180, 780).inside(LG), at(5136 - 1180, 1416 - 780, 1180, 780));
        assert_eq!(at(2000, -300, 9000, 9000).inside(LG), at(2544, -16, 2592, 1432));
    }

    fn window() -> HWND {
        unsafe { CreateWindowExW(Default::default(), w!("STATIC"), w!("test"), WS_OVERLAPPEDWINDOW, 10, 10, 300, 200, None, None, None, None) }.unwrap()
    }

    #[test]
    fn it_opens_where_it_closed() {
        let data = tempfile::tempdir().unwrap();
        let place = WindowPlace::new(Some(data.path()));
        let first = window();
        unsafe {
            // Hidden: nothing to keep yet.
            place.save(first);
            assert!(!data.path().join("window.json").exists());
            let _ = ShowWindow(first, SW_SHOWNOACTIVATE);
            SetWindowPos(first, None, 120, 90, 400, 300, SWP_NOZORDER | SWP_NOACTIVATE).unwrap();
            place.moved(first);
            // Closed from the taskbar while minimized.
            let _ = ShowWindow(first, SW_MINIMIZE);
            place.save(first);
            DestroyWindow(first).unwrap();
        }
        let second = window();
        let next = WindowPlace::new(Some(data.path()));
        next.restore(second);
        assert!(!next.take_maximize());
        let mut rect = RECT::default();
        unsafe { GetWindowRect(second, &mut rect) }.unwrap();
        assert_eq!(Place::new(rect, false), at(120, 90, 400, 300));
        unsafe {
            let _ = ShowWindow(second, SW_MAXIMIZE);
            next.save(second);
            let _ = ShowWindow(second, SW_HIDE);
            DestroyWindow(second).unwrap();
        }
        let third = window();
        let last = WindowPlace::new(Some(data.path()));
        last.restore(third);
        assert!(last.take_maximize() && !last.take_maximize());
        unsafe { DestroyWindow(third) }.unwrap();
    }

    #[test]
    fn a_screen_that_is_gone_or_a_broken_file_leaves_the_window_alone() {
        let data = tempfile::tempdir().unwrap();
        let window = window();
        let mut before = RECT::default();
        unsafe { GetWindowRect(window, &mut before) }.unwrap();
        for text in [serde_json::to_string(&at(90000, 90000, 400, 300)).unwrap(), "broken".into(), serde_json::to_string(&at(0, 0, 0, 0)).unwrap()] {
            fs::write(data.path().join("window.json"), text).unwrap();
            WindowPlace::new(Some(data.path())).restore(window);
            let mut after = RECT::default();
            unsafe { GetWindowRect(window, &mut after) }.unwrap();
            assert_eq!(after, before);
        }
        unsafe { DestroyWindow(window) }.unwrap();
    }
}
