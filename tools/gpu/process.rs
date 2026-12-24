//! This program once more, with other arguments: for the halves of a batch and for `check`.
use std::path::Path;
use std::time::Duration;

/// How long to wait before the next look, when there is a limit.
const NAP: Duration = Duration::from_millis(10);

/// Not std::process on Linux, where that asks for a C library newer than that of many a machine.
#[cfg(unix)]
mod system {
    use super::*;
    use std::ffi::{c_char, c_void, CString};
    use std::os::unix::ffi::OsStringExt;
    use std::ptr::null;
    extern "C" {
        static environ: *const *const c_char;
        fn posix_spawn(id: *mut i32, path: *const c_char, files: *const c_void, how: *const c_void, args: *const *const c_char, env: *const *const c_char) -> i32;
        fn posix_spawn_file_actions_init(files: *mut c_void) -> i32;
        fn posix_spawn_file_actions_addopen(files: *mut c_void, file: i32, path: *const c_char, how: i32, mode: u32) -> i32;
        fn posix_spawn_file_actions_adddup2(files: *mut c_void, from: i32, to: i32) -> i32;
        fn waitpid(id: i32, code: *mut i32, options: i32) -> i32;
        fn kill(id: i32, signal: i32) -> i32;
    }
    pub struct Child(i32);

    pub fn start(args: Vec<String>, out: Option<&Path>) -> std::io::Result<Child> {
        let text = |p: std::ffi::OsString| CString::new(p.into_vec());
        let bob = text(std::env::current_exe()?.into())?;
        let args = args.into_iter().map(CString::new).collect::<Result<Vec<_>, _>>()?;
        let list: Vec<_> = [&bob].into_iter().chain(&args).map(|s| s.as_ptr()).chain([null()]).collect();
        let out = out.map(|p| text(p.into())).transpose()?;
        let mut files = [0u64; 64]; // more than any C library's posix_spawn_file_actions_t
        let f = files.as_mut_ptr().cast();
        let mut id = 0;
        // SAFETY: the list ends in null, and all that these point to lives until the last call is over. Nothing
        // else in the program changes the environment at this time.
        let e = unsafe {
            posix_spawn_file_actions_init(f);
            if let Some(out) = &out {
                posix_spawn_file_actions_addopen(f, 1, out.as_ptr(), 0o1101, 0o644); // write, create, empty
                posix_spawn_file_actions_adddup2(f, 1, 2);
            }
            posix_spawn(&mut id, bob.as_ptr(), f, null(), list.as_ptr(), environ)
        };
        if e == 0 { Ok(Child(id)) } else { Err(std::io::Error::from_raw_os_error(e)) }
    }
    impl Child {
        /// Whether it ended well, or None after stopping it at the limit.
        pub fn end(self, limit: Option<Duration>) -> Option<bool> {
            let (start, mut code) = (std::time::Instant::now(), 0);
            // SAFETY: `code` is one integer, and the number is that of a process that `start` has started.
            unsafe {
                while waitpid(self.0, &mut code, limit.is_some() as i32) == 0 {
                    if limit.is_some_and(|l| start.elapsed() > l) {
                        kill(self.0, 9);
                        waitpid(self.0, &mut code, 0);
                        return None;
                    }
                    std::thread::sleep(NAP);
                }
            }
            Some(code == 0)
        }
    }
}

#[cfg(windows)]
mod system {
    use super::*;
    pub struct Child(std::process::Child);

    pub fn start(args: Vec<String>, out: Option<&Path>) -> std::io::Result<Child> {
        let mut c = std::process::Command::new(std::env::current_exe()?);
        if let Some(out) = out {
            let out = std::fs::File::create(out)?;
            c.stderr(out.try_clone()?).stdout(out);
        }
        c.args(args).spawn().map(Child)
    }
    impl Child {
        /// Whether it ended well, or None after stopping it at the limit.
        pub fn end(mut self, limit: Option<Duration>) -> Option<bool> {
            let start = std::time::Instant::now();
            if let Some(limit) = limit {
                while let Ok(None) = self.0.try_wait() {
                    if start.elapsed() > limit {
                        let _ = self.0.kill();
                        let _ = self.0.wait();
                        return None;
                    }
                    std::thread::sleep(NAP);
                }
            }
            Some(self.0.wait().is_ok_and(|code| code.success()))
        }
    }
}
pub use system::start;

/// The arguments of this process, without its name.
pub fn args() -> Vec<String> {
    #[cfg(windows)]
    let all = crate::host::args();
    #[cfg(not(windows))]
    let all: Vec<_> = std::env::args().collect();
    all[1..].to_vec()
}
