//! Which renderer a scene gets: the cards, the choice on the command line, and what still needs the CPU.
use super::bridge;
use crate::process;
use super::{Hair, Held, Image, Mesh, Past, Real, Scene};
use std::sync::atomic::{AtomicBool, Ordering};

/// Without a flag, a GPU renders if there is one.
pub fn wanted() -> bool {
    bridge::ready().is_ok()
}

/// Whether the command line asks for a card: then one that fails is an error.
static ASKED: AtomicBool = AtomicBool::new(false);

/// `--gpu` (an empty name) or `--device N`.
pub fn choose(n: &str) -> Result<(), String> {
    ASKED.store(true, Ordering::Relaxed);
    if !n.is_empty() {
        bridge::choose(n.parse().map_err(|_| "--device expects gpu, cpu or a number from `devices`".to_owned())?);
    }
    bridge::ready().map_err(|e| format!("{e}\nUse --cpu to render without one."))
}

pub fn devices() -> String {
    bridge::devices()
}

/// Bob's `render`. If nobody asked for a card, one that fails leaves this picture and the rest to the CPU.
#[allow(clippy::too_many_arguments)]
pub fn render(sc: &Scene, parts: &Vec<&Mesh>, gpu: bool, clock: impl Fn(std::time::Instant) -> Real + Copy, start: std::time::Instant, sum: &mut Past, moment: usize, last: bool, held: &mut Held, hair: &mut Hair) -> Result<Image, String> {
    static LOST: AtomicBool = AtomicBool::new(false);
    let gpu = gpu && !LOST.load(Ordering::Relaxed);
    let image = super::render_on(sc, parts, gpu, clock, start, sum, moment, last, held, hair);
    match image {
        Err(e) if gpu && moment == 0 && !ASKED.load(Ordering::Relaxed) => {
            LOST.store(true, Ordering::Relaxed);
            eprintln!("note: rendering on the CPU, because the GPU did not\n  {e}");
            super::render_on(sc, parts, false, clock, start, sum, moment, last, held, hair)
        }
        image => image,
    }
}

/// Set for the processes that share a batch: the number of the card, then the file whose lock is the turn.
const MARK: &str = "BOB_GPU_SHARE";
fn mark() -> Option<(i32, std::ffi::OsString)> {
    let s = std::env::var_os(MARK)?.into_string().ok()?;
    let (card, file) = s.split_once(' ')?;
    Some((card.parse().ok()?, file.into()))
}

/// Linked files may have unrelated names. Only the single-process batch can
/// check them in script order, once the number of frames is known.
fn separate_files(dir: &str, stems: &std::collections::HashSet<String>, exts: &[String]) -> Option<()> {
    let mut files = std::collections::HashSet::new();
    for entry in std::fs::read_dir(if dir.is_empty() { "." } else { dir }).ok()? {
        let entry = entry.ok()?;
        let name = entry.file_name();
        let Some((stem, ext)) = name.to_str()?.rsplit_once('.') else { continue };
        if !exts.iter().any(|e| e.eq_ignore_ascii_case(ext)) {
            continue;
        }
        // A script may have a variant number and then a frame number.
        let stem = stem.to_uppercase();
        let mut base = stem.as_str();
        for _ in 0..2 {
            if stems.contains(base) {
                break;
            }
            let Some((head, suffix)) = base.rsplit_once('_') else { break };
            if suffix.is_empty() || !suffix.bytes().all(|b| b.is_ascii_digit()) {
                break;
            }
            base = head;
        }
        if stems.contains(base) {
            // A dangling link can start resolving when another worker writes.
            if entry.file_type().ok()?.is_symlink() || !files.insert(crate::cli::path_key(entry.path().to_str()?, false)) {
                return None;
            }
        }
    }
    Some(())
}

/// Renders the scripts of a batch in two processes for every card: one reads its next scene while the other
/// has the card. None if this is one of them, or there is nothing to share.
pub fn halves(scripts: &[String], variants: usize, exts: &[String], out_dir: &str) -> Option<Result<(), String>> {
    if scripts.len() < 2 || scripts.iter().any(|s| s == "-") || std::env::var_os(MARK).is_some() {
        return None;
    }
    // Workers cannot see each other's output paths. Leave possible clashes to the
    // single-process check, which knows how many frames each script actually wrote.
    // cup with --ext alt.glb and cup.alt with --ext glb write the same file.
    if exts.iter().any(|e| e.contains('.')) {
        return None;
    }
    let mut stems = std::collections::HashSet::new();
    for script in scripts {
        let stem = std::path::Path::new(script).file_stem()?.to_str()?;
        // Different workers could write Gear.png and gear.png, or chair_0000.png
        // and Chair_0000.png. Only the single-process check knows the volume.
        if !stems.insert(stem.to_uppercase()) {
            return None;
        }
    }
    for stem in &stems {
        if let Some((base, suffix)) = stem.rsplit_once('_') {
            // A still can be a numbered frame. With variants it can also be
            // <base>_<variant>_<frame> when the still's own index has four digits.
            let frame = variants == 0 && suffix.len() == 4 && suffix.bytes().all(|b| b.is_ascii_digit());
            let variant = variants > 1000 && suffix.parse::<usize>().is_ok_and(|i| i < variants);
            if stems.contains(base) && (frame || variant) {
                return None;
            }
        }
    }
    separate_files(out_dir, &stems, exts)?;
    // Filtering by name is ambiguous if a command or option value is also a
    // script (e.g. --ext png with a script called png). Keep all arguments then.
    let args = process::args();
    let names: std::collections::HashSet<_> = scripts.iter().collect();
    if args.iter().filter(|a| names.contains(*a)).ne(scripts) {
        return None;
    }
    let team = bridge::team();
    if team.is_empty() {
        return None;
    }
    // Who holds the lock on its card's file has the card: two at once would only slow each other down.
    let turns: Vec<_> = team.iter().map(|n| std::env::temp_dir().join(format!("bob-gpu-{}-{n}", std::process::id()))).collect();
    for turn in &turns {
        std::fs::File::create(turn).ok()?;
    }
    let several = (team.len() * 2).min(scripts.len());
    let all: Vec<_> = (0..several).map(|k| {
        let mut n = 0;
        let args = args.iter().filter(|a| {
            let script = names.contains(*a);
            n += usize::from(script);
            !script || (n - 1) % several == k
        }).cloned().collect();
        std::env::set_var(MARK, format!("{} {}", team[k % team.len()], turns[k % team.len()].display()));
        process::start(args, None)
    }).collect();
    let mut result = Ok(());
    for one in all {
        match one.map(|p| p.end(None) == Some(true)) {
            Err(e) => result = Err(format!("cannot start another bob-gpu: {e}")),
            Ok(false) => result = Err(String::new()), // it has said why
            Ok(true) => {}
        }
    }
    for turn in turns {
        let _ = std::fs::remove_file(turn);
    }
    Some(result)
}

/// Waits until the other process of a shared batch is done with the card, and has it until this is dropped.
pub(super) fn turn() -> Option<std::fs::File> {
    let file = std::fs::File::open(mark()?.1).ok()?;
    file.lock().ok()?;
    Some(file)
}

/// The card that a process of a shared batch has.
pub(super) fn shared() -> Option<i32> {
    mark().map(|m| m.0)
}

/// Whether the GPU renders this moment of a frame. If not, says once why.
pub(super) fn can(sc: &Scene, parts: &[&Mesh], moment: usize, last: bool) -> bool {
    static CPU: AtomicBool = AtomicBool::new(false);
    static SAID: AtomicBool = AtomicBool::new(false);
    bridge::MOMENT.set((moment as u32, last));
    // The moments of a frame are added up in one place, so the first decides for all of them.
    if moment == 0 {
        CPU.store(holed(sc) || parts.iter().any(|m| flat(m)), Ordering::Relaxed);
    }
    let cpu = CPU.load(Ordering::Relaxed);
    if cpu && !SAID.swap(true, Ordering::Relaxed) {
        let why = if holed(sc) { "it has pictures with holes or of a loaded model" } else { "a part is too small this far from the origin for the GPU" };
        eprintln!("note: rendering on the CPU, because {why}");
    }
    !cpu
}

/// Whether there are pictures with holes or those of a loaded model, which the kernels don't know.
fn holed(sc: &Scene) -> bool {
    sc.images.iter().any(|im| im.cut > 0) || sc.parts.iter().any(|p| p.1.mat.gl > 0)
}

/// Whether single precision would flatten the part, as gpu.rs checks.
fn flat(m: &Mesh) -> bool {
    let (lo, hi) = super::extent(&m.verts);
    super::gpu::check_bounds(lo, hi).is_err()
}
