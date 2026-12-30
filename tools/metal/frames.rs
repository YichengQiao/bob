use crate::text::Fail;
use super::{picture, prepare_frame, render_frames, render_image, write_frame, Interp, Opts, Scene};
use crate::math::Real;
use std::mem;
use std::sync::mpsc::sync_channel;
use std::thread;

pub(super) fn run(
    it: &mut Interp,
    src: &str,
    o: &Opts,
    n: usize,
    fps: usize,
    cold: Real,
    written: &mut Vec<String>,
) -> Result<String, Fail> {
    if !o.metal {
        return render_frames(it, src, o, n, fps, cold, written);
    }
    // The moments of motion blur are added up on the CPU, one after the other.
    if n == 1 || it.scene.render.shutter.0 > 0.0 {
        let mut stats = String::new();
        let mut sum = (Vec::new(), None);
        for k in 0..n {
            stats = write_frame(picture(it, src, o, k, n, fps, &mut sum)?, o, k, n, fps, written)?;
        }
        return Ok(stats);
    }

    // The interpreter holds Rc values, so it stays on this thread. Two rendezvous channels
    // hand over only the current scene and the finished image.
    thread::scope(|scope| {
        let (send_scene, scenes) = sync_channel(0);
        let (send_image, images) = sync_channel(0);
        let mut held = it.held;
        let mut next = mem::replace(it, Interp::new());
        let last = &mut it.scene;
        let renderer = scope.spawn(move || -> Result<(), Fail> {
            for scene in scenes {
                *last = scene?;
                let image = render_image(last, o, &mut (Vec::new(), None), 0, true, &mut held)?;
                if send_image.send(image).is_err() {
                    break;
                }
            }
            Ok(())
        });
        let writer = scope.spawn(move || -> Result<String, Fail> {
            let mut stats = String::new();
            for (k, image) in images.into_iter().enumerate() {
                stats = write_frame(image, o, k, n, fps, written)?;
            }
            Ok(stats)
        });
        for k in 0..n {
            let scene = prepare_frame(&mut next, src, o, crate::math::rl(k as f64), n, fps, true)
                .map(|_| mem::replace(&mut next.scene, Scene::new()));
            let failed = scene.is_err();
            if send_scene.send(scene).is_err() || failed {
                break;
            }
        }
        drop(send_scene);
        // Report a write error from an earlier frame before evaluation or render errors
        // from later ones.
        let stats = writer.join().expect("frame writer panicked")?;
        renderer.join().expect("frame renderer panicked")?;
        Ok(stats)
    })
}
