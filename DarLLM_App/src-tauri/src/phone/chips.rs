//! What people call the chip of a phone, from what Android calls it.

/// Codes that belong to one name, or to one and its faster version with a plus. Others were sold
/// under several names, such as SM8250 (Snapdragon 865 and 870) or MT6991 (Dimensity 9400 and
/// 9500s). Those are shown as they are, and so is any chip that is newer than this list.
const NAMES: [(&str, &str); 43] = [
    ("SM4375", "Snapdragon 4 Gen 1"),
    ("SM4635", "Snapdragon 4s Gen 2"),
    ("SM6125", "Snapdragon 665"),
    ("SM6350", "Snapdragon 690"),
    ("SM6450", "Snapdragon 6 Gen 1"),
    ("SM6475", "Snapdragon 6 Gen 3"),
    ("SM6650", "Snapdragon 6 Gen 4"),
    ("SM7125", "Snapdragon 720G"),
    ("SM7225", "Snapdragon 750G"),
    ("SM7350", "Snapdragon 780G"),
    ("SM7435", "Snapdragon 7s Gen 2"),
    ("SM7450", "Snapdragon 7 Gen 1"),
    ("SM7475", "Snapdragon 7+ Gen 2"),
    ("SM7550", "Snapdragon 7 Gen 3"),
    ("SM7675", "Snapdragon 7+ Gen 3"),
    ("SM7750", "Snapdragon 7 Gen 4"),
    ("SM8150", "Snapdragon 855"),
    ("SM8350", "Snapdragon 888"),
    ("SM8450", "Snapdragon 8 Gen 1"),
    ("SM8475", "Snapdragon 8+ Gen 1"),
    ("SM8550", "Snapdragon 8 Gen 2"),
    ("SM8635", "Snapdragon 8s Gen 3"),
    ("SM8650", "Snapdragon 8 Gen 3"),
    ("SM8735", "Snapdragon 8s Gen 4"),
    ("SM8750", "Snapdragon 8 Elite"),
    ("SM8845", "Snapdragon 8 Gen 5"),
    ("SM8850", "Snapdragon 8 Elite Gen 5"),
    ("SM8950", "Snapdragon 8 Elite Gen 6"),
    ("SM8975", "Snapdragon 8 Elite Extreme Gen 6"),
    ("MT6983", "Dimensity 9000"),
    ("MT6985", "Dimensity 9200"),
    ("MT6993", "Dimensity 9500"),
    ("S5E8825", "Exynos 1280"),
    ("S5E8835", "Exynos 1380"),
    ("S5E8845", "Exynos 1480"),
    ("S5E8855", "Exynos 1580"),
    ("S5E8865", "Exynos 1680"),
    ("S5E9840", "Exynos 2100"),
    ("S5E9925", "Exynos 2200"),
    ("S5E9945", "Exynos 2400"),
    ("S5E9955", "Exynos 2500"),
    ("S5E9965", "Exynos 2600"),
    ("S5E3830", "Exynos 850"),
];

const MAX: usize = 60;

/// Android says "unknown" when the maker of the phone did not fill it in.
fn said(text: &str) -> Option<&str> {
    Some(text.trim()).filter(|text| !text.is_empty() && !text.eq_ignore_ascii_case("unknown"))
}

/// The name of the chip, such as "Snapdragon 8 Gen 2", "MediaTek MT6991" or "Google Tensor G4".
pub fn name(maker: &str, model: &str, cpuinfo: &str) -> Option<String> {
    let old = || cpuinfo.lines().find_map(|line| line.strip_prefix("Hardware")).map(|rest| rest.trim_start_matches([' ', '\t', ':']));
    let model = said(model).or_else(|| old().and_then(said))?;
    // Older phones put the maker in front of the code: "Qualcomm Technologies, Inc SM8150".
    let known = model.split(|c: char| !c.is_ascii_alphanumeric()).find_map(|word| {
        NAMES.iter().find(|(code, _)| word.to_ascii_uppercase().starts_with(code)).map(|(_, name)| (*name).to_owned())
    });
    let maker = match said(maker) {
        Some("QTI") => "Qualcomm",
        Some("Mediatek") => "MediaTek",
        other => other.unwrap_or_default(),
    };
    let plain = || format!("{maker} {model}").trim().chars().take(MAX).collect();
    Some(known.unwrap_or_else(plain))
}

/// The name of the graphics, such as "Adreno 740" from "Adreno (TM) 740".
pub fn gpu(renderer: &str) -> Option<String> {
    let words: Vec<&str> = renderer.split_whitespace().filter(|word| *word != "(TM)").collect();
    said(&words.join(" ")).map(|name| name.chars().take(MAX).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chips_have_the_names_that_people_know() {
        let named = |maker, model, cpuinfo| name(maker, model, cpuinfo).unwrap_or_default();
        assert_eq!(named("QTI", "SM8550", ""), "Snapdragon 8 Gen 2");
        assert_eq!(named("Samsung", "s5e9945", ""), "Exynos 2400");
        assert_eq!(named("Mediatek", "MT6985W/CZA", ""), "Dimensity 9200");
        // One code for several names, or a new one: no guess.
        assert_eq!(named("Mediatek", "MT6991", ""), "MediaTek MT6991");
        assert_eq!(named("QTI", "SM9999", ""), "Qualcomm SM9999");
        assert_eq!(named("Google", "Tensor G4", ""), "Google Tensor G4");
        // Before Android 12.
        assert_eq!(named("", "", "Hardware\t: Qualcomm Technologies, Inc SM8150\n"), "Snapdragon 855");
        assert_eq!(named("unknown", "unknown", "Hardware\t: Kirin980\n"), "Kirin980");
        assert_eq!(name("unknown", "unknown", "processor : 0"), None);
    }

    #[test]
    fn graphics_have_a_short_name() {
        assert_eq!(gpu("Adreno (TM) 740").as_deref(), Some("Adreno 740"));
        assert_eq!(gpu("Mali-G715").as_deref(), Some("Mali-G715"));
        assert_eq!(gpu(""), None);
    }
}
