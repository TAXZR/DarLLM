//! What the model reads before it answers.
//!
//! A phone reads slowly, perhaps 50 words a second, so this stays short. The engine
//! keeps what it read, so the start of a conversation should also stay the same.

use serde_json::{json, Value};

use super::catalog::Model;
use super::store::{Memory, Turn};
use crate::error::{ApiError, ApiResult};

/// How much the engine holds: the instructions, the conversation and the answer.
pub const CONTEXT: usize = 8192;
pub const MAX_ANSWER: usize = 1536;
/// What is left for the instructions and the conversation.
pub const ROOM: usize = CONTEXT - MAX_ANSWER - 256;

const BASE: &str = include_str!("base_prompt.md");
/// Its words about where the model is.
const HERE: &str = "runs on the user's own phone";

/// What the model is. Without it a model makes something up, or says that it is a secret.
pub fn about(model: &Model, parameters: Option<u64>) -> String {
    let size = match parameters {
        Some(n) if n >= 1_000_000_000 => format!(", and it has about {:.1} billion parameters", n as f64 / 1e9),
        Some(n) => format!(", and it has about {} million parameters", n / 1_000_000),
        None => String::new(),
    };
    format!("The model behind you is {} from {}{size}. Tell the user when they ask.", model.name, model.maker)
}

/// What the paired computer's model reads instead. The computer adds which model it is.
pub fn on_the_computer(memory: &Memory) -> String {
    let base = BASE.trim().replacen(HERE, "runs on the user's own computer, while they write to you from their phone", 1);
    with_facts(base, memory)
}

pub fn system(about: &str, memory: &Memory) -> String {
    with_facts(format!("{}\n\n{about}", BASE.trim()), memory)
}

fn with_facts(text: String, memory: &Memory) -> String {
    match facts(memory) {
        facts if facts.is_empty() => text,
        facts => format!("{text}\n\nWhat the user wants you to know about them:\n{facts}"),
    }
}

/// What the user wrote about themselves, or nothing while they have it off.
pub fn facts(memory: &Memory) -> String {
    if !memory.enabled {
        return String::new();
    }
    let p = &memory.profile;
    let fields =
        [("Name", &p.name), ("University", &p.university), ("Major", &p.major), ("Preferred language", &p.language)];
    let mut facts: Vec<String> =
        fields.iter().filter(|(_, value)| !value.is_empty()).map(|(label, value)| format!("{label}: {value}")).collect();
    if !p.notes.is_empty() {
        facts.push(p.notes.clone());
    }
    facts.join("\n")
}

/// What the model should know about its name, only when the message asks about it. In every
/// conversation, the meaning slips into answers about other things. DarLLM_Core does the same.
pub fn own_name(message: &str) -> &'static str {
    if asks_for_name(message) {
        "\n\nThe user asks about your name. It is DarLLM. In Arabic, say: اسمي DarLLM. \"Dar\" is Arabic for home (بيت), \
         because you run on the user's own device, and LLM stands for large language model."
    } else {
        ""
    }
}

/// Whole words only, so that a word that holds another one does not count. The rules and the
/// examples (tests/data/own_name.json) are those of DarLLM_Core's own_name.py.
fn asks_for_name(message: &str) -> bool {
    message.lines().any(line_asks_for_name)
}

fn line_asks_for_name(line: &str) -> bool {
    let plain: String = line.chars().filter_map(fold).collect::<String>().to_lowercase().replace("dar llm", "darllm");
    let words: Vec<&str> = plain.split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).collect();
    let phrase = |phrase: &[&str]| words.windows(phrase.len()).any(|part| part == phrase);
    if ["اسمك", "واسمك", "باسمك", "تسميتك"].iter().any(|word| words.contains(word)) || phrase(&["your", "name"]) || phrase(&["who", "are", "you"]) {
        return true;
    }
    if words.windows(2).any(|w| (["من", "مين", "منو"].contains(&w[0]) && ["انت", "تكون"].contains(&w[1]))
        || (["ليش", "لماذا", "مين", "من"].contains(&w[0]) && w[1] == "سموك")) {
        return true;
    }
    const BEFORE: [&str; 12] =
        ["معني", "معناه", "معناها", "يعني", "تعني", "ليش", "لماذا", "اسم", "mean", "meaning", "name", "called"];
    const AFTER: [&str; 6] = ["معناه", "معناها", "يعني", "تعني", "mean", "means"];
    words.iter().enumerate().filter(|(_, word)| **word == "darllm").any(|(at, _)| {
        let (before, after) = (&words[..at], &words[at + 1..]);
        before.iter().any(|word| BEFORE.contains(word))
            || after.iter().any(|word| AFTER.contains(word))
            || after.windows(2).any(|w| w[0].starts_with("stand") && w[1] == "for")
    })
}

/// One way to write letters and digits that people write in several. None for vowel marks and stretching.
pub fn fold(letter: char) -> Option<char> {
    Some(match letter {
        '\u{064B}'..='\u{065F}' | '\u{0640}' | '\u{0670}' => return None,
        'أ' | 'إ' | 'آ' | 'ٱ' => 'ا',
        'ى' | 'ی' | 'ئ' => 'ي',
        'ک' => 'ك',
        'ة' => 'ه',
        'ؤ' => 'و',
        '٠'..='٩' => char::from(b'0' + (letter as u32 - '٠' as u32) as u8),
        '۰'..='۹' => char::from(b'0' + (letter as u32 - '۰' as u32) as u8),
        other => other,
    })
}

/// Guess how many tokens a text takes. Every model counts differently.
pub fn tokens(text: &str) -> usize {
    let cost: f64 = text
        .chars()
        .map(|c| match c {
            'a'..='z' => 0.4,
            'A'..='Z' => 0.6,
            '\u{0620}'..='\u{064A}' => 0.5,
            ' ' => 0.1,
            c if c > '\u{FFFF}' => 3.0,
            '\u{0660}'..='\u{0669}' => 2.0,
            _ => 1.0,
        })
        .sum();
    cost as usize + 8
}

/// Returns the messages for the engine. The oldest turns leave when they do not fit.
///
/// They leave many at a time. If one left with every question, the start would change
/// each time, and the engine would read the whole conversation again each time.
pub fn fit(system: &str, turns: &[Turn], room: usize) -> ApiResult<Vec<Value>> {
    let room = room.saturating_sub(tokens(system));
    let sizes: Vec<usize> = turns.iter().map(|turn| tokens(&turn.content)).collect();
    if sizes.last().is_some_and(|last| *last > room) {
        return Err(ApiError::new("prompt_too_long", "The message is longer than the model can hold."));
    }
    let extra = sizes.iter().sum::<usize>().saturating_sub(room);
    let step = (room / 3).max(1);
    let leave = extra.div_ceil(step) * step;
    let mut start = 0;
    let mut left = 0;
    while left < leave && start + 1 < turns.len() {
        left += sizes[start];
        start += 1;
    }
    // Many models refuse a chat that does not start with a question, or where one
    // side speaks twice in a row, as after an answer that failed.
    while start + 1 < turns.len() && turns[start].role != "user" {
        start += 1;
    }
    let mut messages: Vec<(String, String)> = Vec::new();
    for Turn { role, content: text, .. } in &turns[start..] {
        match messages.last_mut() {
            Some(last) if last.0 == *role => {
                last.1 += "\n\n";
                last.1 += text;
            }
            _ => messages.push((role.clone(), text.clone())),
        }
    }
    let mut result = vec![json!({ "role": "system", "content": system })];
    result.extend(messages.into_iter().map(|(role, text)| json!({ "role": role, "content": text })));
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_computers_model_is_not_told_that_it_is_on_the_phone() {
        let text = on_the_computer(&Memory::default());
        assert!(BASE.contains(HERE) && !text.contains(HERE) && text.contains("own computer"));
    }

    fn said(role: &str, text: &str) -> Turn {
        Turn { role: role.into(), content: text.into(), cut: false }
    }

    fn talk(count: usize, length: usize) -> Vec<Turn> {
        (0..count).map(|n| said(["user", "assistant"][n % 2], &format!("{n:04}{}", "ا".repeat(length)))).collect()
    }

    #[test]
    fn a_short_talk_is_whole() {
        let messages = fit("s", &talk(5, 10), ROOM).unwrap();
        assert_eq!(messages.len(), 6);
        assert_eq!(messages[0]["role"], "system");
    }

    #[test]
    fn old_turns_leave_and_the_start_stays_for_a_while() {
        let start = |count| fit("s", &talk(count, 400), 4000).unwrap()[1]["content"].as_str().unwrap()[..4].to_owned();
        let starts: Vec<String> = (21..61).step_by(2).map(start).collect();
        let mut different = starts.clone();
        different.dedup();
        assert!(different.len() < starts.len() / 2, "{starts:?}");
        for count in (1..61).step_by(2) {
            let messages = fit("s", &talk(count, 400), 4000).unwrap();
            let size: usize = messages.iter().map(|m| tokens(m["content"].as_str().unwrap())).sum();
            assert!(size <= 4000 && messages[1]["role"] == "user");
            assert!(messages.last().unwrap()["content"].as_str().unwrap().starts_with(&format!("{:04}", count - 1)));
        }
    }

    #[test]
    fn a_side_never_speaks_twice() {
        let turns = ["a", "b"].map(|text| said("user", text));
        let messages = fit("s", &turns, ROOM).unwrap();
        assert_eq!(messages[1]["content"], "a\n\nb");
        assert_eq!(messages.len(), 2);
    }

    #[test]
    fn a_message_that_never_fits_is_refused() {
        assert_eq!(fit("s", &talk(1, 100_000), ROOM).unwrap_err().code, "prompt_too_long");
    }

    #[test]
    fn the_model_knows_what_it_is() {
        let model = &super::super::catalog::tested()[0];
        assert!(about(model, Some(4_540_000_000)).contains("Gemma 4 E4B from Google, and it has about 4.5 billion"));
        assert!(about(model, Some(752_000_000)).contains("752 million"));
        assert!(!about(model, None).contains("parameters"));
    }

    #[test]
    fn the_name_is_explained_only_when_asked() {
        let messages: Value =
            serde_json::from_str(include_str!("../../../../DarLLM_Core/tests/data/own_name.json")).unwrap();
        let all = |name: &str| messages[name].as_array().unwrap().iter().map(|m| m.as_str().unwrap()).collect::<Vec<_>>();
        for asked in all("asked") {
            assert!(own_name(asked).contains("home"), "{asked}");
        }
        for other in all("other") {
            assert!(own_name(other).is_empty(), "{other}");
        }
    }

    #[test]
    fn memory_is_there_only_when_it_is_on() {
        let mut memory = Memory::default();
        let bare = system("About.", &memory);
        assert_eq!(bare, format!("{}\n\nAbout.", BASE.trim()));
        memory.profile.notes = "أحب الاختصار".into();
        assert!(system("About.", &memory).ends_with("أحب الاختصار"));
        memory.enabled = false;
        assert_eq!(system("About.", &memory), bare);
    }
}
