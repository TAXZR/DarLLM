//! What decides which models suit this phone. Nothing here leaves it.

use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Barrier;
use std::time::{Duration, Instant};

/// All the memory of the phone, in bytes. Read only after the user agreed.
pub fn ram() -> Option<u64> {
    parse_ram(&std::fs::read_to_string("/proc/meminfo").ok()?)
}

fn parse_ram(text: &str) -> Option<u64> {
    let line = text.lines().find_map(|line| line.strip_prefix("MemTotal:"))?;
    line.trim().trim_end_matches("kB").trim().parse::<u64>().ok().map(|kb| kb * 1024)
}

/// Bytes that the app may still write. Zero when that cannot be found out.
pub fn disk_free(path: &Path) -> u64 {
    fs4::available_space(path).unwrap_or(0)
}

/// How many threads the engine gets: one for each strong core.
///
/// A phone has a few strong cores and some small ones that save the battery. Every
/// thread waits for the slowest, so a small core makes the answer slower, not faster.
/// How strong each one is belongs to the specs, so without the user's consent
/// (`allowed`) this is only half of the cores.
pub fn threads(allowed: bool) -> usize {
    let all = std::thread::available_parallelism().map_or(4, |n| n.get());
    if !allowed {
        return strong_cores(&[], all);
    }
    let read = |file: &str| -> Vec<u64> {
        (0..all)
            .map_while(|n| std::fs::read_to_string(format!("/sys/devices/system/cpu/cpu{n}/{file}")).ok()?.trim().parse().ok())
            .collect()
    };
    let capacity = read("cpu_capacity");
    let power = if capacity.len() == all { capacity } else { read("cpufreq/cpuinfo_max_freq") };
    strong_cores(&power, all)
}

fn strong_cores(power: &[u64], all: usize) -> usize {
    let best = power.iter().max().copied().unwrap_or(0);
    let strong = if power.len() == all && best > 0 {
        power.iter().filter(|p| **p * 10 >= best * 6).count()
    } else {
        all / 2
    };
    // One strong core alone is slower than two of any kind. More than six only make heat.
    strong.clamp(2, 6).min(all.max(1))
}

/// What decides which models suit the phone.
#[derive(Clone, Copy, Debug)]
pub struct Power {
    pub ram: u64,
    /// Bytes of a model that the processor goes through in a second.
    pub rate: u64,
}

/// For a phone that was not measured: about what a good phone of the middle class does.
pub const USUAL_RATE: u64 = 15_200_000_000;
/// The smallest model whose speed says how fast a bigger one would be.
pub const TELLING: u64 = 1_000_000_000;
/// What one strong core can calculate, however fast the memory is. Published runs of llama.cpp
/// come near it: 29 GB/s on a Snapdragon 8 Gen 2 (5 strong cores), about 25 on a Dimensity
/// 9500s (4). On a Snapdragon 778G the memory is the limit, at 16.
const CORE: u64 = 6_000_000_000;
/// The most without the instructions for small numbers, which chips before about 2018 lack.
/// Then multiplying takes longer than reading. An estimate, on the careful side.
const OLD_CHIP: u64 = 5_000_000_000;

/// From the best that is known: real answers, or else the measured memory.
pub fn rate(answered: Option<u64>, read: Option<u64>, cores: usize, multiplies_fast: bool) -> u64 {
    let limit = if multiplies_fast { CORE * cores as u64 } else { OLD_CHIP };
    // The engine does not reach all that the memory gives.
    answered.unwrap_or_else(|| read.map_or(USUAL_RATE, |read| read / 10 * 8).min(limit))
}

/// Whether the processor has the instructions that the engine is fast with. True when unknown.
pub fn multiplies_fast() -> bool {
    std::fs::read_to_string("/proc/cpuinfo").map_or(true, |text| has_dot_product(&text))
}

fn has_dot_product(cpuinfo: &str) -> bool {
    let mut lines = cpuinfo.lines().filter_map(|line| line.strip_prefix("Features")).peekable();
    // The big and the small cores are listed one by one, and the engine needs it in all.
    lines.peek().is_none() || lines.all(|line| line.split_whitespace().any(|name| name == "asimddp"))
}

/// Bytes that this many threads together read from the memory in a second. That is what limits
/// an answer: each word needs the whole model once, and it is far bigger than the caches.
///
/// So any phone is judged by what it does, also with a chip that nobody has heard of. It takes
/// less than half a second. The best round counts, since a core needs some time to speed up.
pub fn read_rate(threads: usize) -> Option<u64> {
    const ALL: usize = 96 << 20;
    const LONG_ENOUGH: Duration = Duration::from_millis(400);
    let threads = threads.max(1);
    let numbers = ALL / size_of::<u64>() / threads;
    let (gate, done, best) = (Barrier::new(threads), AtomicBool::new(false), AtomicU64::new(0));
    std::thread::scope(|scope| {
        for number in 0..threads {
            let (gate, done, best) = (&gate, &done, &best);
            scope.spawn(move || {
                let part = vec![number as u64 + 1; numbers];
                gate.wait();
                let start = Instant::now();
                while !done.load(Ordering::SeqCst) {
                    gate.wait();
                    let round = Instant::now();
                    std::hint::black_box(std::hint::black_box(&part).iter().fold(0u64, |sum, n| sum.wrapping_add(*n)));
                    gate.wait();
                    if number == 0 {
                        let bytes = (numbers * threads * size_of::<u64>()) as f64;
                        best.fetch_max((bytes / round.elapsed().as_secs_f64()) as u64, Ordering::SeqCst);
                        done.store(start.elapsed() > LONG_ENOUGH, Ordering::SeqCst);
                    }
                    gate.wait(); // So that all of them see the same `done`.
                }
            });
        }
    });
    Some(best.into_inner()).filter(|rate| *rate > 0)
}

/// What the chip and its graphics are called. Only shown: a name does not decide anything.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Names {
    pub chip: Option<String>,
    pub gpu: Option<String>,
}

impl Names {
    /// From what Android says. `maker` and `model` are empty before Android 12.
    #[cfg_attr(not(any(target_os = "android", test)), allow(dead_code))]
    pub fn new(maker: &str, model: &str, gpu: &str) -> Self {
        let cpuinfo = std::fs::read_to_string("/proc/cpuinfo").unwrap_or_default();
        Self { chip: super::chips::name(maker, model, &cpuinfo), gpu: super::chips::gpu(gpu) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_memory() {
        assert_eq!(parse_ram("MemFree: 1 kB\nMemTotal:        7654321 kB\n"), Some(7_654_321 * 1024));
        assert_eq!(parse_ram("nothing"), None);
    }

    #[test]
    fn small_cores_do_not_count() {
        assert_eq!(strong_cores(&[250, 250, 250, 250, 800, 800, 800, 1024], 8), 4);
        assert_eq!(strong_cores(&[300, 300, 300, 300, 300, 300, 1024, 1024], 8), 2);
        assert_eq!(strong_cores(&[1000; 8], 8), 6);
        assert_eq!(strong_cores(&[], 8), 4);
        assert_eq!(strong_cores(&[], 1), 1);
    }

    #[test]
    fn the_speed_comes_from_the_best_that_is_known() {
        const GB: u64 = 1_000_000_000;
        assert_eq!(rate(None, None, 4, true), USUAL_RATE);
        assert_eq!(rate(None, Some(17 * GB), 4, true), 136 * GB / 10);
        assert_eq!(rate(None, Some(45 * GB), 5, true), 30 * GB);
        assert_eq!(rate(None, Some(30 * GB), 4, false), OLD_CHIP);
        assert_eq!(rate(None, None, 4, false), OLD_CHIP);
        assert_eq!(rate(Some(9 * GB), Some(30 * GB), 4, false), 9 * GB);
    }

    #[test]
    fn old_cores_are_known() {
        assert!(has_dot_product("processor : 0\nFeatures\t: fp asimd asimddp i8mm\nFeatures\t: fp asimd asimddp\n"));
        assert!(!has_dot_product("Features\t: fp asimd asimddp\nFeatures\t: fp asimd crc32\n"));
        assert!(has_dot_product("flags : sse2"));
    }

    #[test]
    fn the_memory_is_measured_quickly() {
        let start = Instant::now();
        for threads in [1, 3] {
            let rate = read_rate(threads).unwrap();
            assert!((100_000_000..2_000_000_000_000).contains(&rate), "{rate}");
        }
        assert!(start.elapsed() < Duration::from_secs(20)); // Much less, but not on a busy computer.
    }
}
