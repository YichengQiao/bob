//! Which renderer a scene gets. Without `--gpu` or `--cpu`, Metal has it where it can, and Bob's own on the
//! processor, which knows everything, has the rest: then a note on standard error says why.
use super::render;
use crate::lang::Scene;
use crate::math::rl;
use std::sync::atomic::{AtomicBool, Ordering};

/// Whether `--gpu` was given: then what Metal can't do is an error.
static ASKED: AtomicBool = AtomicBool::new(false);
static SAID: AtomicBool = AtomicBool::new(false);

pub(super) fn ask() -> bool {
    ASKED.store(true, Ordering::Relaxed);
    true
}

/// What the scene has that the shaders don't know.
fn lacks(sc: &Scene) -> Option<&'static str> {
    Some(if sc.furry() {
        "fur"
    } else if sc.air.fps > rl(0.0) {
        "snow, rain, lit fog and wind"
    } else if sc.images.iter().any(|im| im.cut > 0) || sc.parts.iter().any(|p| p.1.mat.gl > 0) {
        "pictures with holes and those of loaded models"
    } else {
        return None;
    })
}

/// An error, if Metal was asked for and does not know what is in the scene.
pub(super) fn check(sc: &Scene) -> Result<(), String> {
    match lacks(sc) {
        Some(what) if ASKED.load(Ordering::Relaxed) => Err(format!("Metal does not support {what}; use --cpu")),
        _ => Ok(()),
    }
}

/// Whether to try Metal for the scene.
pub(super) fn metal(sc: &Scene) -> bool {
    // check() has no pictures yet, so some of this may be new here.
    if let Some(what) = lacks(sc) {
        note(&format!("Metal does not support {what}"));
        return false;
    }
    if ASKED.load(Ordering::Relaxed) {
        return true;
    }
    match render::device() {
        Ok(_) => true,
        Err(e) => {
            note(e.trim_end_matches(" Use the CPU renderer."));
            false
        }
    }
}

/// Whether the processor takes over after this error.
pub(super) fn instead(e: &str) -> bool {
    if ASKED.load(Ordering::Relaxed) {
        return false;
    }
    note(e);
    true
}

fn note(why: &str) {
    if !SAID.swap(true, Ordering::Relaxed) {
        eprintln!("note: rendering on the CPU: {why}");
    }
}
