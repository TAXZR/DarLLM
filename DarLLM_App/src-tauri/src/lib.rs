//! DarLLM's window. On a computer it talks to DarLLM_Core; a phone has its own core here.

mod error;
mod kept;
mod link;
mod reports;
mod updates;

#[cfg(desktop)]
mod app_icon;
#[cfg(desktop)]
mod attachments;
#[cfg(desktop)]
mod core_process;
#[cfg(desktop)]
mod desktop;
#[cfg(desktop)]
mod lending;
#[cfg(desktop)]
mod profile;
#[cfg(all(desktop, windows))]
mod overlay_guard;
#[cfg(all(desktop, windows))]
mod recovery;
#[cfg(all(desktop, windows))]
mod window_place;
#[cfg(all(desktop, windows))]
mod windows_home;

#[cfg(mobile)]
mod mobile;
#[cfg(any(mobile, test))]
#[cfg_attr(not(mobile), allow(dead_code))]
mod phone;

#[cfg(desktop)]
pub use desktop::run;
#[cfg(mobile)]
pub use mobile::run;

/// Removes the complete lines from `buffer`, leaving an unfinished tail.
/// Works on bytes because a chunk may end in the middle of an Arabic letter.
pub(crate) fn take_lines(buffer: &mut Vec<u8>) -> Vec<String> {
    let Some(end) = buffer.iter().rposition(|b| *b == b'\n') else {
        return Vec::new();
    };
    let complete: Vec<u8> = buffer.drain(..=end).collect();
    complete
        .split(|b| *b == b'\n')
        .filter(|line| !line.iter().all(u8::is_ascii_whitespace))
        .map(|line| String::from_utf8_lossy(line).into_owned())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::take_lines;

    #[test]
    fn lines_survive_splits_inside_a_letter() {
        let whole = "{\"chunk\":\"هلا\"}\n{\"done\":true}\n".as_bytes();
        for cut in 0..whole.len() {
            let mut buffer = whole[..cut].to_vec();
            let mut lines = take_lines(&mut buffer);
            buffer.extend_from_slice(&whole[cut..]);
            lines.extend(take_lines(&mut buffer));
            assert_eq!(lines, ["{\"chunk\":\"هلا\"}", "{\"done\":true}"]);
            assert!(buffer.is_empty());
        }
    }
}
