//! `check`: renders small scenes on the card and on the CPU, compares them, measures how fast the card is and
//! writes one file for the people who make Bob. Every picture is made by a process of its own, so that one that
//! crashes or hangs leaves the others.
use crate::process;
use std::fmt::Write;
use std::path::PathBuf;
use std::time::{Duration, Instant};

macro_rules! scenes {
    ($($name:literal)*) => { [$(($name, include_str!(concat!("scenes/", $name, ".pipe")))),*] };
}
/// From the simplest to those that need the most of the card.
const SCENES: [(&str, &str); 15] = scenes!("cut" "still" "lamp" "sky" "image" "photo" "room" "glass" "water" "house" "flag" "blur" "fur" "rain" "snow");
const FILES: [(&str, &[u8]); 4] = [("flag.obj", include_bytes!("scenes/flag.obj")), ("sky24.hdr", include_bytes!("scenes/sky24.hdr")),
    ("tile12.hdr", include_bytes!("scenes/tile12.hdr")), ("waves.hdr", include_bytes!("scenes/waves.hdr"))];
const SIZE: [&str; 4] = ["--size", "480x270", "--spp", "64"];
const REPORT: &str = "bob-gpu-report.zip";

struct Check {
    folder: PathBuf,
    card: Vec<String>,
    lines: String,
    wrong: usize,
    /// What goes into the report beside its lines.
    files: Vec<(String, Vec<u8>)>,
}

struct Picture {
    size: (usize, usize),
    /// Three bytes to a pixel, from 0 to 255.
    values: Vec<f64>,
}

fn ms(line: &str, what: &str) -> f64 {
    line.split_once(what).and_then(|s| s.1.split_once("ms")?.0.parse().ok()).unwrap_or(0.0)
}

/// The speed test has 16 times the pixels of the comparison, at the same sample count.
/// Allow twice that growth (there may also be more strands of fur), with a hard stop.
fn speed_limit(line: &str) -> u64 {
    ((ms(line, "trace=") * 32.0 / 1e3).ceil() as u64).clamp(300, 1800)
}

#[test]
fn speed_limit_follows_the_small_render() {
    assert_eq!(speed_limit("render backend=gpu as=3987.096ms trace=24343.900ms finish=1.799ms"), 780);
    assert_eq!(speed_limit("render backend=gpu as=30000ms trace=6435.105ms"), 300);
    assert_eq!(speed_limit("render backend=gpu trace=124000ms"), 1800);
    assert_eq!(speed_limit(""), 300);
}

impl Check {
    fn say(&mut self, line: &str) {
        println!("{line}");
        self.lines += line;
        self.lines.push('\n');
    }

    fn fail(&mut self, line: &str) {
        self.wrong += 1;
        self.say(&format!("FAIL {line}"));
    }

    /// Runs bob-gpu in the folder of the scenes. What it said, if it ended well, else why not. The files are named
    /// without the folder: it may have the name of a person in it, and what is said goes into the report.
    fn bob(&mut self, name: &str, args: &[&str], limit: u64) -> Result<String, String> {
        let log = self.folder.join("log");
        let args = args.iter().map(|a| a.to_string()).collect();
        let end = process::start(args, Some(&log)).map_err(|e| e.to_string())?.end(Some(Duration::from_secs(limit)));
        let said = String::from_utf8_lossy(&std::fs::read(&log).unwrap_or_default()).into_owned();
        let short = said.lines().filter(|l| ["error", "note", "gpu:", "bob stopped"].iter().any(|w| l.starts_with(w))).collect::<Vec<_>>().join("\n");
        self.files.push((format!("{name}.txt"), said.clone().into_bytes()));
        match end {
            Some(true) => Ok(said),
            Some(false) => Err(format!("ended with an error\n{short}")),
            None => Err(format!("did not end within {limit} s\n{short}")),
        }
    }

    /// A picture of a scene. The line about the render, and the bytes of the picture.
    fn render(&mut self, name: &str, scene: &str, how: &[&str], limit: u64) -> Result<(String, Vec<u8>), String> {
        let out = format!("{name}.png");
        let said = self.bob(name, &[&["render", "--out", &out, &format!("{scene}.pipe")][..], how].concat(), limit)?;
        let line = said.lines().find(|l| l.starts_with("render ")).unwrap_or_default().to_owned();
        Ok((line, std::fs::read(out).map_err(|e| e.to_string())?))
    }

    fn on_card(&mut self, name: &str, scene: &str, more: &[&str], limit: u64) -> Result<(String, Vec<u8>), String> {
        let card = self.card.clone();
        let how: Vec<_> = card.iter().map(|s| s.as_str()).chain(more.iter().copied()).collect();
        let got = self.render(name, scene, &how, limit)?;
        if !got.0.contains("backend=gpu") {
            return Err("was not rendered on the card".to_owned());
        }
        Ok(got)
    }

    /// Whether the card's picture is the CPU's but for the noise.
    fn compare(&mut self, name: &str, scene: &str, size: &[&str], speeds: &mut [(&str, u64)]) {
        let card = self.on_card(&format!("{name}-card"), scene, size, 180);
        let (line, card) = match card {
            Ok(p) => p,
            Err(e) => return self.fail(&format!("{name}: {e}")),
        };
        if let Some((_, limit)) = speeds.iter_mut().find(|(s, _)| *s == name) {
            *limit = speed_limit(&line);
        }
        let cpu = match self.render(&format!("{name}-cpu"), scene, &[&["--cpu"], size].concat(), 1800) {
            Ok(p) => p.1,
            Err(e) => return self.fail(&format!("{name} on the CPU: {e}")),
        };
        let (Some(a), Some(b)) = (picture(&cpu), picture(&card)) else { return self.fail(&format!("{name}: a picture that is none")) };
        let mean = |p: &Picture| p.values.iter().sum::<f64>().max(1.0);
        let (off, wide, ratio) = (far(&a.values, &b.values), far(&blocks(&a), &blocks(&b)), mean(&b) / mean(&a));
        let line = format!("{name:6} {:5.1} dB, brightness x{ratio:.4}, areas differ by {wide:.2} of 255", 20.0 * (255.0 / off.max(1e-3)).log10());
        if a.size != b.size || !(off < 13.0 && wide < 1.5 && (ratio - 1.0).abs() < 0.02) {
            self.fail(&line);
            self.files.push((format!("{name}-card.png"), card));
            self.files.push((format!("{name}-cpu.png"), cpu));
        } else {
            self.say(&format!("ok   {line}"));
        }
    }

    /// Whether the card gives the same bytes in another way.
    fn same(&mut self, what: &str, first: &Result<Vec<u8>, String>, second: Result<Vec<u8>, String>) {
        match (first, second) {
            (Ok(a), Ok(b)) if *a == b => self.say(&format!("ok   {what}: the same picture")),
            (Ok(_), Ok(_)) => self.fail(&format!("{what}: not the same picture")),
            (Err(e), _) => self.fail(&format!("{what}: {e}")),
            (_, Err(e)) => self.fail(&format!("{what}: {e}")),
        }
    }

    fn all(&mut self) {
        self.say("-- every scene on the card and on this machine's CPU, 480x270, 64 samples, no denoiser");
        let mut speeds = ["still", "room", "house", "rain", "snow", "fur"].map(|name| (name, 300));
        for (name, _) in SCENES {
            self.compare(name, name, &SIZE, &mut speeds);
        }
        self.compare("large", "cut", &["--size", "3840x2160", "--spp", "4"], &mut []);

        let one = self.on_card("again1", "room", &SIZE, 180).map(|p| p.1);
        let two = self.on_card("again2", "room", &SIZE, 180).map(|p| p.1);
        self.same("the same scene twice", &one, two);
        std::env::set_var("BOB_GPU_SLICE", "10");
        let two = self.on_card("short", "room", &SIZE, 180).map(|p| p.1);
        std::env::remove_var("BOB_GPU_SLICE");
        self.same("in launches of 10 ms", &one, two);
        let card = self.card.clone();
        let args = [&["eval", "--ext", "png", "--out-dir", "many", "still.pipe", "room.pipe", "lamp.pipe", "cut.pipe"][..], &card.iter().map(|s| s.as_str()).collect::<Vec<_>>(), &SIZE].concat();
        let two = std::fs::create_dir("many").map_err(|e| e.to_string()).and_then(|_| self.bob("batch", &args, 180))
            .and_then(|_| std::fs::read("many/room.png").map_err(|e| e.to_string()));
        self.same("among others in a batch", &one, two);

        self.say("-- how fast, 1920x1080, 64 samples, no denoiser");
        for (name, limit) in speeds {
            let start = Instant::now();
            match self.on_card(&format!("{name}-fast"), name, &["--size", "1920x1080", "--spp", "64"], limit) {
                Ok((line, _)) => {
                    let line = format!("{name:6} trace {:.2} s, before it {:.2} s, whole program {:.2} s", ms(&line, "trace=") / 1e3, ms(&line, " as=") / 1e3, start.elapsed().as_secs_f64());
                    self.say(&line);
                }
                Err(e) => self.fail(&format!("{name}: {e}")),
            }
        }
    }
}

fn picture(png: &[u8]) -> Option<Picture> {
    let mut im = crate::mesh::Img::default();
    if !crate::uv::decode_png(png, false, &mut im) {
        return None;
    }
    let (w, h) = (im.w, im.h);
    let to = |x: crate::math::Real| x.to_f32() as f64 * 255.0;
    Some(Picture { size: (w, h), values: (0..w * h).map(|i| im.at(i)).flat_map(|p| [to(p.x), to(p.y), to(p.z)]).collect() })
}

/// The root of the mean square of the differences.
fn far(a: &[f64], b: &[f64]) -> f64 {
    (a.iter().zip(b).map(|(x, y)| (x - y) * (x - y)).sum::<f64>() / a.len().max(1) as f64).sqrt()
}

/// The mean colours of squares, in which the noise is gone and a wrong light is not.
fn blocks(p: &Picture) -> Vec<f64> {
    const SIDE: usize = 15;
    let ((w, h), mut out) = (p.size, Vec::new());
    for y in (0..(h + 1).saturating_sub(SIDE)).step_by(SIDE) {
        for x in (0..(w + 1).saturating_sub(SIDE)).step_by(SIDE) {
            for c in 0..3 {
                let row = |j: usize| (0..SIDE).map(|i| p.values[((y + j) * w + x + i) * 3 + c]).sum::<f64>();
                out.push((0..SIDE).map(row).sum::<f64>() / (SIDE * SIDE) as f64);
            }
        }
    }
    out
}

/// The system and the processor, without the name of the machine or of its owner.
fn machine() -> String {
    let read = |path: &str| std::fs::read_to_string(path).unwrap_or_default();
    let after = |text: &str, key: &str| text.lines().find_map(|l| l.strip_prefix(key)).unwrap_or_default().trim_matches([' ', '\t', ':', '=', '"']).to_owned();
    let mut s = format!("{} {}", std::env::consts::OS, std::env::consts::ARCH);
    for part in [read("/proc/sys/kernel/osrelease").trim().to_owned(), after(&read("/etc/os-release"), "PRETTY_NAME"), after(&read("/proc/cpuinfo"), "model name"),
        after(&read("/proc/driver/nvidia/version"), "NVRM version"),
        std::env::var("PROCESSOR_IDENTIFIER").unwrap_or_default()] {
        if !part.is_empty() {
            let _ = write!(s, ", {part}");
        }
    }
    s
}

/// The files in one that is not packed any smaller.
fn zip(files: &[(String, Vec<u8>)]) -> Vec<u8> {
    let (mut out, mut list) = (Vec::new(), Vec::new());
    let table = crate::export::crc_table();
    for (name, data) in files {
        let mut head = Vec::new();
        // Version, flags, packing, time and date (1 January 2026), then the sum, both sizes and the lengths of the name and of nothing.
        for n in [20u16, 0, 0, 0, 46 << 9 | 1 << 5 | 1] {
            head.extend(n.to_le_bytes());
        }
        for n in [crate::export::crc(&table, data), data.len() as u32, data.len() as u32, name.len() as u32] {
            head.extend(n.to_le_bytes());
        }
        list.extend(b"PK\x01\x02\x14\0");
        list.extend(&head);
        list.extend([0; 10]);
        list.extend((out.len() as u32).to_le_bytes());
        list.extend(name.as_bytes());
        out.extend(b"PK\x03\x04");
        out.extend(head);
        out.extend(name.as_bytes());
        out.extend(data);
    }
    let (at, n) = (out.len() as u32, files.len() as u16);
    out.extend(&list);
    out.extend(b"PK\x05\x06\0\0\0\0");
    out.extend([n.to_le_bytes(), n.to_le_bytes()].concat());
    out.extend([(list.len() as u32).to_le_bytes(), at.to_le_bytes()].concat());
    out.extend([0; 2]);
    out
}

/// `check [N]`, where N is a number from `devices`.
pub fn run(args: &[String], version: &str, url: &str) -> Result<(), String> {
    let start = Instant::now();
    let card = match args {
        [] => vec!["--gpu".to_owned()],
        [n] if n.parse::<u32>().is_ok() => vec!["--device".to_owned(), n.clone()],
        _ => return Err("check takes nothing, or the number of a card from `devices`".to_owned()),
    };
    let folder = std::env::temp_dir().join(format!("bob-gpu-check-{}", std::process::id()));
    let mut c = Check { folder, card, lines: String::new(), wrong: 0, files: Vec::new() };
    c.say(&format!("bob-gpu {version} check, {}, {} threads", machine(), std::thread::available_parallelism().map_or(1, |n| n.get())));
    c.say(crate::render::devices().trim_end());
    std::env::set_var("BOB_GPU_TIMES", "1");
    let here = std::env::current_dir().map_err(|e| e.to_string())?;
    let made = std::fs::create_dir(&c.folder).and_then(|_| {
        for (name, text) in SCENES {
            let text = text.replace("\nrender(size", "\nrender(denoise=false, size").replace("\nphoto(size", "\nphoto(denoise=false, size");
            std::fs::write(c.folder.join(format!("{name}.pipe")), text)?;
        }
        FILES.iter().try_for_each(|(name, data)| std::fs::write(c.folder.join(name), data))?;
        std::env::set_current_dir(&c.folder) // the scenes name their pictures without a folder
    });
    match (made, crate::render::choose(args.first().map_or("", |s| s))) {
        (Err(e), _) => c.fail(&format!("cannot write to the folder for passing files: {e}")),
        (_, Err(e)) => c.fail(&format!("no card to check: {}", e.lines().next().unwrap_or_default())),
        _ => c.all(),
    }
    let _ = std::env::set_current_dir(&here).and_then(|_| std::fs::remove_dir_all(&c.folder));
    let head = format!("{} in {:.0} s", if c.wrong == 0 { "PASSED".to_owned() } else { format!("{} FAILED", c.wrong) }, start.elapsed().as_secs_f64());
    let mut files = vec![("report.txt".to_owned(), format!("{head}\n{}", c.lines).into_bytes())];
    files.append(&mut c.files);
    std::fs::write(REPORT, zip(&files)).map_err(|e| format!("cannot write {REPORT} here: {e}"))?;
    println!("{head}\n\nPlease send {REPORT}, which is in this folder now: drop it into a new issue at {url}/issues\n\
              It has the lines above, what the program said for every picture, and pictures that are wrong. Your name is not in it.");
    if c.wrong == 0 { Ok(()) } else { Err(String::new()) }
}
