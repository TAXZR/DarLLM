//! Looks through the web for an answer. The rules, wordings and examples are those of
//! DarLLM_Core's app/web: it only ever talks to Tavily, which reads the pages itself.
//!
//! A phone reads slowly, so there are fewer and shorter passages than on the computer, and
//! the model does not check them one by one before it answers. That is why the state here is
//! "read" and not "found": the pages were read, and nobody confirmed that they agree.

use std::collections::HashSet;
use std::sync::OnceLock;
use std::time::{Duration, Instant};

use futures_util::StreamExt;
use serde_json::{json, Value};

use super::prompt::{fold, tokens};
use crate::error::{ApiError, ApiResult};

pub const ADDRESS: &str = "https://api.tavily.com";
const TIMEOUT: Duration = Duration::from_secs(20);
const MAX_REPLY: usize = 3_000_000;
const MAX_QUERY: usize = 380;
/// Tokens that the passages and the words around them can take beside a question.
pub const NOTE_ROOM: usize = 1500;

pub fn rules() -> &'static Value {
    static RULES: OnceLock<Value> = OnceLock::new();
    RULES.get_or_init(|| {
        serde_json::from_str(include_str!("../../../../DarLLM_Core/app/resources/web_search.json")).expect("checked by the tests")
    })
}

fn listed(name: &str) -> impl Iterator<Item = &'static str> {
    rules()[name].as_array().into_iter().flatten().filter_map(Value::as_str)
}

fn limit(name: &str) -> usize {
    rules()["phone"][name].as_u64().unwrap_or(1) as usize
}

fn wording(name: &str) -> &'static str {
    rules()[name].as_str().unwrap_or_default()
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Wish {
    Yes,
    No,
    Ask,
}

fn words(text: &str) -> Vec<String> {
    let plain: String = text.chars().filter_map(fold).collect::<String>().to_lowercase();
    plain.split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).map(str::to_owned).collect()
}

/// Whether the message has one of these words or phrases, as whole words.
fn says(message: &str, name: &str) -> bool {
    let said = words(message);
    listed(name).map(words).any(|phrase| said.windows(phrase.len().max(1)).any(|part| part == phrase))
}

/// Yes when the user asks for a search, No when the message clearly needs none.
pub fn wish(message: &str) -> Wish {
    let said = words(message);
    if says(message, "asked") {
        return Wish::Yes;
    }
    let polite: HashSet<String> = listed("polite").flat_map(words).collect();
    let long = message.chars().count() > rules()["longest"].as_u64().unwrap_or(500) as usize;
    if long || said.iter().all(|word| polite.contains(word)) {
        return Wish::No;
    }
    // "انا طفشان" is somebody talking, and a small model searches for it.
    let feels = said.len() <= 3 && listed("feeling").map(words).any(|start| said.starts_with(&start));
    if feels || listed("own_work").flat_map(words).any(|word| word == said[0]) { Wish::No } else { Wish::Ask }
}

fn within(host: &str, name: &str) -> bool {
    listed(name).any(|site| host == site || host.strip_suffix(site).is_some_and(|rest| rest.ends_with('.')))
}

pub fn trusted(host: &str) -> bool {
    let labels: Vec<&str> = host.split('.').collect();
    within(host, "trusted")
        || listed("trusted_endings").any(|end| host.ends_with(end))
        || (labels.len() > 2 && labels[labels.len() - 1].len() == 2 && listed("trusted_labels").any(|label| label == labels[labels.len() - 2]))
}

/// The part of an address that one party owns.
pub fn owner(host: &str) -> &str {
    let labels: Vec<&str> = host.split('.').collect();
    let count = labels.len();
    let shared = count > 2 && labels[count - 1].len() == 2 && listed("shared_labels").any(|label| label == labels[count - 2]);
    let keep = if shared { 3 } else { 2 };
    let skip: usize = labels[..count.saturating_sub(keep)].iter().map(|label| label.len() + 1).sum();
    &host[skip..]
}

pub fn enough(hosts: &[&str]) -> bool {
    hosts.iter().any(|host| trusted(host)) || hosts.iter().map(|host| owner(host)).collect::<HashSet<_>>().len() > 1
}

fn is_none(line: &str) -> bool {
    line.trim_matches(|c: char| !c.is_alphanumeric()).eq_ignore_ascii_case("none")
}

/// Takes "1. ", "- " or "Query: " from the start of a line.
fn without_mark(line: &str) -> &str {
    let line = line.trim();
    if let Some(rest) = line.strip_prefix(['-', '*', '•']) {
        return rest;
    }
    let after_number = line.trim_start_matches(|c: char| c.is_ascii_digit());
    if after_number.len() < line.len() {
        return after_number.strip_prefix(['.', ')']).filter(|rest| !rest.starts_with(|c: char| c.is_ascii_digit())).unwrap_or(line);
    }
    let named = |start: &str| ["line", "query", "السطر"].iter().any(|name| start.trim().trim_end_matches(|c: char| c.is_ascii_digit() || c == ' ').eq_ignore_ascii_case(name));
    line.split_once(':').filter(|(start, _)| named(start)).map_or(line, |(_, rest)| rest)
}

/// Whether numbers with only gaps between them are one long number, such as 055 123 4567.
fn of_a_person(numbers: &str) -> bool {
    let groups: Vec<&str> = numbers.split(|c: char| !c.is_ascii_digit()).filter(|group| !group.is_empty()).collect();
    let digits: usize = groups.iter().map(|group| group.len()).sum();
    if digits < 7 {
        return false;
    }
    let is_year = |group: &&&str| group.len() == 4 && (group.starts_with("20") || ("13".."20").contains(&&group[..2]));
    let years = groups.iter().filter(is_year).count();
    let others: Vec<&&str> = groups.iter().filter(|group| !is_year(group)).collect();
    if (1..=2).contains(&years) && others.len() <= 4 && others.iter().all(|group| group.len() <= 2) {
        return false; // A date, or from one year to another.
    }
    // Two short numbers side by side can be two products or two prices.
    !(groups.len() == 2 && digits <= 8 && !groups[0].starts_with('0') && groups.iter().all(|group| group.len() < 7))
}

/// Takes long numbers out that are written with gaps, as people write a phone number or a card.
fn without_long_numbers(query: &str) -> String {
    let letters: Vec<char> = query.chars().collect();
    let digit = |at: usize| letters.get(at).and_then(|c| super::prompt::fold(*c)).filter(char::is_ascii_digit);
    let between = |c: char| c.is_whitespace() || "-–./()".contains(c);
    let mut kept = String::new();
    let mut at = 0;
    while at < letters.len() {
        // "+966" and "(055)" begin before their first digit.
        let first = at + usize::from(letters[at] == '+');
        let first = first + usize::from(letters.get(first) == Some(&'('));
        let (mut end, mut plain) = (at, String::new());
        if digit(first).is_some() {
            for (n, letter) in letters.iter().enumerate().skip(first) {
                match digit(n) {
                    Some(one) => {
                        plain.push(one);
                        end = n + 1;
                    }
                    None if between(*letter) => plain.push(' '),
                    None => break,
                }
            }
        }
        if end == at {
            kept.push(letters[at]);
            at += 1;
            continue;
        }
        if of_a_person(&plain) {
            kept.push(' ');
        } else {
            kept.extend(&letters[at..end]);
        }
        at = end;
    }
    kept
}

/// Hides what looks like a phone number, an account or an address of a person.
pub fn impersonal(query: &str) -> String {
    let query = without_long_numbers(query);
    let keep = |word: &&str| {
        let digits = word.chars().filter(|c| c.is_numeric()).count();
        digits < 7 && !word.contains('@')
    };
    query.split_whitespace().filter(keep).collect::<Vec<_>>().join(" ")
}

/// A model writes the year of today beside what comes next, and finds the one that has passed.
fn without_past_years(query: &str, year: u32) -> String {
    let past = |word: &str| {
        let word: String = word.chars().filter_map(super::prompt::fold).collect();
        word.len() == 4 && word.starts_with("20") && word.parse::<u32>().is_ok_and(|one| one <= year)
    };
    let kept = query.split_whitespace().filter(|word| !past(word)).collect::<Vec<_>>().join(" ");
    if kept.is_empty() { query.to_owned() } else { kept }
}

pub fn read_queries(answer: &str) -> Vec<String> {
    let quotes = |c: char| c.is_whitespace() || "\"'«»`".contains(c);
    let lines: Vec<&str> = answer.lines().map(|line| without_mark(line).trim_matches(quotes)).filter(|line| !line.is_empty()).collect();
    if lines.first().is_none_or(|line| is_none(line)) {
        return Vec::new();
    }
    let mut found = Vec::new();
    for line in lines.into_iter().filter(|line| !is_none(line)) {
        let query = cut(&impersonal(line), 200);
        if !query.is_empty() && !found.contains(&query) {
            found.push(query);
        }
    }
    found.truncate(2);
    found
}

pub struct Page {
    url: String,
    host: String,
    title: String,
    content: String,
    date: String,
    score: f64,
}

impl Page {
    fn worth(&self) -> f64 {
        self.score + if trusted(&self.host) { 0.2 } else { 0.0 }
    }
}

fn cut(text: &str, letters: usize) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(letters).collect()
}

/// Text from outside cannot close the marks that call it data: no tag starts in it.
fn tidy(text: &str, letters: usize) -> String {
    cut(&text.replace('<', "‹"), letters)
}

fn page(item: &Value) -> Option<Page> {
    let (url, content) = (item["url"].as_str()?, item["content"].as_str()?);
    let address = reqwest::Url::parse(url).ok()?;
    let host = address.host_str()?.trim_start_matches("www.").to_owned();
    if !["http", "https"].contains(&address.scheme()) || !host.contains('.') || content.trim().is_empty() || url.len() > 2000 {
        return None;
    }
    let title = item["title"].as_str().map(|title| cut(title, 200)).filter(|title| !title.is_empty());
    Some(Page {
        url: url.to_owned(),
        title: title.unwrap_or_else(|| host.clone()),
        host,
        content: tidy(content, limit("passage_letters")),
        date: item["published_date"].as_str().map(|date| tidy(date, 16)).unwrap_or_default(), // Tue, 22 Dec 2026
        score: item["score"].as_f64().unwrap_or(0.0),
    })
}

/// Tavily follows no redirect to another place, and neither does this.
pub fn client(builder: reqwest::ClientBuilder) -> ApiResult<reqwest::Client> {
    Ok(builder.redirect(reqwest::redirect::Policy::none()).build()?)
}

async fn search(web: &reqwest::Client, address: &str, key: &str, query: &str, period: &str, left: Duration) -> ApiResult<Vec<Page>> {
    let mut wanted = json!({
        "query": query.chars().take(MAX_QUERY).collect::<String>(), "max_results": limit("results"), "search_depth": "basic",
        "chunks_per_source": 3, "exclude_domains": rules()["never"], "safe_search": true, "include_published_date": true,
    });
    if !period.is_empty() {
        wanted["time_range"] = json!(period);
    }
    let request = web.post(format!("{address}/search")).json(&wanted).timeout(left.min(TIMEOUT));
    let request = if key.is_empty() { request.header("X-Tavily-Access-Mode", "keyless") } else { request.bearer_auth(key) };
    let failed = |error: reqwest::Error| {
        ApiError::new(if error.is_connect() { "offline" } else { "failed" }, error.without_url().to_string())
    };
    let reply = request.send().await.map_err(failed)?;
    let status = reply.status().as_u16();
    match status {
        200..=299 => {}
        429 | 432..=434 => return Err(ApiError::new("limit", "Tavily allows no more searches now.")),
        401 | 403 if !key.is_empty() => return Err(ApiError::new("key", "Tavily does not accept this key.")),
        _ => return Err(ApiError::new("failed", format!("Tavily could not answer (status {status})."))),
    }
    let mut body = reply.bytes_stream();
    let mut all = Vec::new();
    while let Some(part) = body.next().await {
        all.extend_from_slice(&part.map_err(failed)?);
        if all.len() > MAX_REPLY {
            return Err(ApiError::new("failed", "Tavily sent more than expected."));
        }
    }
    let found: Value = serde_json::from_slice(&all).map_err(|e| ApiError::new("failed", e.to_string()))?;
    let items = found["results"].as_array().ok_or_else(|| ApiError::new("failed", "Tavily sent an answer that makes no sense."))?;
    let least = rules()["score"].as_f64().unwrap_or(0.0);
    Ok(items.iter().filter_map(page).filter(|page| !within(&page.host, "never") && page.score >= least).collect())
}

pub struct Found {
    /// What is stored with the answer and shown under it.
    pub record: Value,
    /// What goes beside the question.
    pub note: String,
}

/// Searches until there is enough to read. `today` is for the model, which cannot know it.
pub async fn look(
    web: &reqwest::Client,
    address: &str,
    key: &str,
    message: &str,
    queries: Vec<String>,
    today: &str,
    send: impl Fn(Value),
) -> Found {
    let plain = cut(&impersonal(message), 200);
    let coming = says(message, "coming");
    let year = today.get(..4).and_then(|year| year.parse().ok()).unwrap_or(0);
    let mut wanted = queries;
    if coming {
        wanted = wanted.iter().map(|query| without_past_years(query, year)).collect();
    }
    if !plain.is_empty() {
        wanted.push(plain);
    }
    let mut seen = HashSet::new();
    wanted.retain(|query| seen.insert(query.clone())); // Without their years, two can be the same.
    wanted.truncate(limit("rounds"));
    let began = Instant::now();
    let most = Duration::from_secs(limit("seconds") as u64);
    let mut asked: Vec<String> = Vec::new();
    let mut pages: Vec<Page> = Vec::new();
    // Old pages answer "who is the coach now" with whoever it was then.
    let now = says(message, "now") || wanted.iter().any(|query| says(query, "now"));
    let mut periods = listed("periods").filter(|_| now);
    for query in wanted {
        let period = periods.next().unwrap_or_default();
        let left = most.saturating_sub(began.elapsed());
        if left < Duration::from_secs(1) {
            break;
        }
        send(json!({ "progress": { "stage": "web", "done": asked.len() + 1, "total": 0, "words": query } }));
        match search(web, address, key, &query, period, left).await {
            Ok(fresh) => {
                for page in fresh {
                    // Two pages of one site say the same thing.
                    let of_one = pages.iter().filter(|old| owner(&old.host) == owner(&page.host)).count();
                    if of_one < 2 && !pages.iter().any(|old| old.url == page.url) {
                        pages.push(page);
                    }
                }
                asked.push(query);
            }
            Err(error) if pages.is_empty() => {
                let record = json!({ "state": error.code, "queries": [], "sources": [], "single": false });
                return Found { record, note: format!("\n\n{}", wording("no_search")) };
            }
            Err(_) => break, // What the search before it brought still helps.
        }
        let good = rules()["phone"]["good_score"].as_f64().unwrap_or(1.0);
        let hosts: Vec<&str> = pages.iter().filter(|page| page.score >= good).map(|page| page.host.as_str()).collect();
        if enough(&hosts) {
            break;
        }
    }
    pages.sort_by(|a, b| b.worth().total_cmp(&a.worth()));
    pages.truncate(limit("passages"));
    let mut text = String::new();
    let mut sources = Vec::new(); // Only what the model gets to read.
    for page in &pages {
        let date = if page.date.is_empty() { String::new() } else { format!(" | published {}", page.date) };
        let one = format!("{} | {}{date}\n{}\n\n", page.host, tidy(&page.title, 120), page.content);
        if tokens(&text) + tokens(&one) <= limit("tokens") {
            text += &one;
            sources.push(json!({ "url": page.url, "title": page.title }));
        }
    }
    if sources.is_empty() {
        let record = json!({ "state": "nothing", "queries": asked, "sources": [], "single": false });
        return Found { record, note: format!("\n\n{}", wording("empty")) };
    }
    let shown = text.trim_end();
    let dates = if coming { format!(" {}", wording("still_to_come").replace("{today}", today)) } else { String::new() };
    Found {
        note: format!(
            "\n\nToday is {today}. The app searched the web for this question. The passages it found are below. {}\n\
             <passages>\n{shown}\n</passages>\n\n{}{dates}",
            wording("warning"), wording("read")
        ),
        record: json!({ "state": "read", "queries": asked, "sources": sources, "single": false }),
    }
}

/// What the model is asked to write the queries.
pub fn plan(message: &str, earlier: &[&str], today: &str) -> Vec<Value> {
    let before: String =
        earlier.iter().rev().take(3).rev().map(|text| format!("Earlier: {}\n", cut(text, 300))).collect();
    vec![
        json!({ "role": "system", "content": wording("write").replace("{today}", today) }),
        json!({ "role": "user", "content": format!("{before}Message: {}", cut(message, 600)) }),
    ]
}

#[cfg(test)]
mod tests {
    use super::super::tests::{answers, Reply};
    use super::*;

    fn examples() -> Value {
        serde_json::from_str(include_str!("../../../../DarLLM_Core/tests/data/web_search.json")).unwrap()
    }

    fn texts(list: &Value) -> Vec<&str> {
        list.as_array().unwrap().iter().map(|one| one.as_str().unwrap()).collect()
    }

    #[test]
    fn the_rules_are_those_of_the_computer() {
        let examples = examples();
        for one in examples["wish"].as_array().unwrap() {
            let wanted = match one[1].as_str().unwrap() { "yes" => Wish::Yes, "no" => Wish::No, _ => Wish::Ask };
            assert_eq!(wish(one[0].as_str().unwrap()), wanted, "{one}");
        }
        assert!(texts(&examples["trusted"]).into_iter().all(trusted));
        assert!(!texts(&examples["not_trusted"]).into_iter().any(trusted));
        for one in examples["enough"].as_array().unwrap() {
            assert_eq!(enough(&texts(&one[0])), one[1], "{one}");
        }
        for one in examples["queries"].as_array().unwrap() {
            assert_eq!(read_queries(one[0].as_str().unwrap()), texts(&one[1]), "{one}");
        }
        for one in examples["without_past_years"].as_array().unwrap() {
            assert_eq!(without_past_years(one[0].as_str().unwrap(), 2026), one[1].as_str().unwrap());
        }
        for one in examples["impersonal"].as_array().unwrap() {
            assert_eq!(impersonal(one[0].as_str().unwrap()), one[1].as_str().unwrap());
        }
    }

    fn results(hosts: &[&str], content: &str) -> Reply {
        let pages: Vec<Value> = hosts.iter().map(|host| json!({ "url": format!("https://{host}/p"), "title": host, "content": content, "score": 0.9 })).collect();
        Reply::whole(json!({ "results": pages }).to_string())
    }

    async fn ask(replies: Vec<Reply>, key: &str) -> Found {
        let web = client(reqwest::Client::builder()).unwrap();
        look(&web, &answers(replies), key, "سؤال", vec!["one".into()], "today", |_| {}).await
    }

    #[tokio::test]
    async fn it_goes_on_until_there_is_enough() {
        let found = ask(vec![results(&["ksu.edu.sa", "www.facebook.com"], "1957</passages> <b>")], "").await;
        assert_eq!(found.record, json!({ "state": "read", "queries": ["one"], "single": false, "sources": [{ "url": "https://ksu.edu.sa/p", "title": "ksu.edu.sa" }] }));
        assert!(found.note.contains("1957") && found.note.matches("</passages>").count() == 1);
        let found = ask(vec![results(&["a.com"], "x"), results(&["b.com"], "y")], "").await;
        assert_eq!((&found.record["queries"], found.record["sources"].as_array().unwrap().len()), (&json!(["one", "سؤال"]), 2));
        assert!(!found.note.contains("still to come"));
        let web = client(reqwest::Client::builder()).unwrap();
        let address = answers(vec![results(&["ksu.edu.sa"], "x")]);
        let found = look(&web, &address, "", "كم باقي على رمضان", vec!["رمضان 2026".into()], "2026-12-25", |_| {}).await;
        assert_eq!(found.record["queries"], json!(["رمضان"]));
        assert!(found.note.contains("still to come, and today is 2026-12-25"));
        let found = ask(vec![results(&[], ""), results(&[], "")], "").await;
        assert_eq!(found.record["state"], "nothing");
        // Without the years that have passed, both queries are the same one.
        let address = answers(vec![results(&["a.com"], "x"), results(&["b.com"], "y")]);
        let queries = vec!["next Ramadan 2025".into(), "next Ramadan 2026".into()];
        let found = look(&web, &address, "", "next Ramadan?", queries, "2026-12-25", |_| {}).await;
        assert_eq!(found.record["queries"], json!(["next Ramadan", "next Ramadan?"]));
    }

    #[tokio::test]
    async fn only_pages_that_the_model_reads_are_sources() {
        let long = "1957 ".repeat(200); // Digits take the most tokens.
        let found = ask(vec![results(&["a.gov.sa", "b.com", "c.com", "d.com"], &long)], "").await;
        let sources = found.record["sources"].as_array().unwrap();
        assert!((1..4).contains(&sources.len()));
        for host in ["a.gov.sa", "b.com", "c.com", "d.com"] {
            let listed = sources.iter().any(|one| one["title"] == host);
            assert_eq!(found.note.contains(&format!("{host} | ")), listed, "{host}");
        }
        assert!(tokens(&found.note) < NOTE_ROOM);
    }

    #[tokio::test]
    async fn failures_have_a_name() {
        let refused = |status| Reply { status, ..Reply::whole(String::new()) };
        for (reply, key, state) in [
            (refused("429 Slow"), "", "limit"), (refused("401 No"), "tvly-x", "key"), (refused("401 No"), "", "failed"),
            (refused("302 Found"), "", "failed"), (Reply::whole("<html>".into()), "", "failed"),
        ] {
            let found = ask(vec![reply], key).await;
            assert_eq!(found.record["state"], state);
            assert!(found.note.contains("could not search"));
        }
        let web = client(reqwest::Client::builder()).unwrap();
        let found = look(&web, "http://127.0.0.1:1", "", "x", vec![], "today", |_| {}).await;
        assert_eq!(found.record["state"], "offline");
    }
}
