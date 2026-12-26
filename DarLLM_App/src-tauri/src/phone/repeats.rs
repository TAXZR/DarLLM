//! What the model is told when a question comes again, or when the user wants more than
//! the last answer. The rules and their reasons are those of DarLLM_Core's repeats.py.

use std::collections::HashSet;
use std::sync::OnceLock;

use serde_json::{json, Value};

use super::prompt::fold;
use super::store::Turn;

#[derive(Default)]
pub struct Hint {
    /// question, still (a question for the third time), new, order, more or fresh. Empty when the message is an ordinary one.
    pub kind: &'static str,
    pub note: String,
    /// Settings for the engine, over the usual ones.
    pub sampling: Value,
}

pub fn hint(message: &str, earlier: &[Turn]) -> Hint {
    let kind = kind(message, earlier);
    if kind.is_empty() {
        return Hint::default();
    }
    let rules = rules();
    // An improved text or program may well keep most of the old one.
    let mut sampling = if kind == "order" { json!({}) } else { rules["no_copying"].clone() };
    if kind == "new" {
        sampling["temperature"] = rules["temperature_new"].clone();
    }
    Hint { kind, note: format!("\n\n{}", rules["notes"][kind].as_str().unwrap_or_default()), sampling }
}

fn kind(message: &str, earlier: &[Turn]) -> &'static str {
    let said = words(message);
    let any = |name: &str| {
        let listed = listed(name);
        said.iter().any(|word| listed.contains(word))
    };
    let plain = listed("plain");
    if said.iter().all(|word| plain.contains(word)) {
        return "";
    }
    let answered_last = earlier.len() >= 2 && answered(earlier, earlier.len() - 2);
    // "Do not repeat it, describe". Every word must be of that sort: "do not repeat the test" is about something else.
    let known = ["plain", "tell", "more", "not", "again", "said"].map(listed);
    let all_known = said.iter().all(|word| known.iter().any(|list| list.contains(word)));
    if answered_last && all_known && any("not") && any("again") {
        return "fresh";
    }
    let number = |name: &str| rules()[name].as_u64().unwrap_or(0) as usize;
    let questions = earlier.iter().enumerate().rev().filter(|(_, turn)| turn.role == "user").take(number("reach"));
    let again = questions.filter(|(at, turn)| words(&turn.content) == said && answered(earlier, *at));
    let times = again.count();
    if times > 0 {
        let question = if times == 1 { "question" } else { "still" };
        return if listed("question").contains(&said[0]) {
            question
        } else if any("new") {
            "new"
        } else if message.contains(['?', '؟']) || any("question") {
            question
        } else {
            "order"
        };
    }
    if said.len() <= number("longest") && any("tell") && any("more") && answered_last {
        return "more";
    }
    ""
}

/// Whether the message at this place got a whole answer. After one that was cut, the question is still open.
fn answered(earlier: &[Turn], at: usize) -> bool {
    earlier.get(at + 1).is_some_and(|answer| answer.role == "assistant" && !answer.cut)
}

fn words(text: &str) -> Vec<String> {
    let plain = text.chars().filter_map(fold).collect::<String>().to_lowercase();
    plain.split(|c: char| !c.is_alphanumeric()).filter(|word| !word.is_empty()).map(str::to_owned).collect()
}

fn listed(name: &str) -> HashSet<String> {
    words(rules()["words"][name].as_str().unwrap_or_default()).into_iter().collect()
}

fn rules() -> &'static Value {
    static RULES: OnceLock<Value> = OnceLock::new();
    RULES.get_or_init(|| {
        let text = include_str!("../../../../DarLLM_Core/app/resources/repeats.json");
        serde_json::from_str(text).expect("the file is part of the app")
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_message_that_repeats_is_noticed() {
        let talks: Value =
            serde_json::from_str(include_str!("../../../../DarLLM_Core/tests/data/repeats.json")).unwrap();
        for talk in talks.as_array().unwrap() {
            let mut earlier = Vec::new();
            for turn in talk["before"].as_array().unwrap() {
                let text = |at: usize| turn[at].as_str().unwrap_or_default().to_owned();
                earlier.push(Turn { role: "user".into(), content: text(0), cut: false });
                if !text(1).is_empty() {
                    earlier.push(Turn { role: "assistant".into(), content: text(1), cut: !text(2).is_empty() });
                }
            }
            let found = hint(talk["message"].as_str().unwrap(), &earlier);
            assert_eq!(found.kind, talk["kind"].as_str().unwrap(), "{talk}");
            assert_eq!(found.note.is_empty(), found.kind.is_empty());
        }
    }
}
