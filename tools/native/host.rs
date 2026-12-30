//! What Bob needs from the system beyond Rust's standard library, for the builds by build.py.
//! On Linux and macOS that is close to nothing.

/// Runs Bob. A panic is a line on standard error and the exit code 101, with no window of the system's.
pub fn start(run: fn()) {
    std::panic::set_hook(Box::new(|p| {
        let what = p.payload();
        let what = what.downcast_ref::<String>().map(|s| s.as_str()).or(what.downcast_ref::<&str>().copied());
        eprintln!("bob stopped: {}", what.unwrap_or("panic"));
        std::process::exit(101);
    }));
    #[cfg(all(target_feature = "avx2", target_os = "macos"))]
    processor::check();
    run();
}

pub use system::{cores, place};
#[cfg(windows)]
pub use system::{file_id, memory};

/// The arguments, with the scripts that a pattern such as `*.pipe` or `parts\*.pipe` stands for: the shells of
/// Windows pass it on as it is. One that fits nothing stays, so that the error names it.
#[cfg(windows)]
pub fn args() -> Vec<String> {
    let mut out = Vec::new();
    for a in std::env::args_os() {
        let a = a.to_string_lossy().into_owned();
        let cut = a.rfind(['/', '\\', ':']).map_or(0, |i| i + 1);
        let (dir, name) = a.split_at(cut);
        let mut some = Vec::new();
        if name.contains(['*', '?']) && name.ends_with(".pipe") {
            for f in std::fs::read_dir(if dir.is_empty() { "." } else { dir }).into_iter().flatten().flatten() {
                let f = f.file_name().to_string_lossy().into_owned();
                if fits(name, &f) {
                    some.push([dir, &f[..]].concat());
                }
            }
            some.sort();
        }
        if some.is_empty() {
            some.push(a);
        }
        out.append(&mut some);
    }
    out
}

/// Whether the name fits the pattern: `*` stands for any characters, `?` for one.
#[cfg(windows)]
fn fits(p: &str, s: &str) -> bool {
    let mut parts = p.split('*');
    let mut name = s.chars();
    let same = |a: char, b: Option<char>| b.is_some_and(|b| a == '?' || a.eq_ignore_ascii_case(&b));

    // Before the first star and after the last, the positions are fixed.
    if !parts.next().unwrap().chars().all(|a| same(a, name.next())) {
        return false;
    }
    let Some(end) = parts.next_back() else { return name.as_str().is_empty() };
    if !end.chars().rev().all(|a| same(a, name.next_back())) {
        return false;
    }
    if parts.clone().next().is_none() {
        return true;
    }

    // Between stars take the first match, leaving as much as possible for the rest.
    let folded = name.as_str().to_ascii_lowercase();
    let mut name = folded.chars();
    for part in parts {
        if !part.contains('?') {
            let Some((_, rest)) = name.as_str().split_once(&part.to_ascii_lowercase()) else { return false };
            name = rest.chars();
            continue;
        }
        loop {
            let mut rest = name.clone();
            if part.chars().all(|a| same(a, rest.next())) {
                name = rest;
                break;
            }
            if name.next().is_none() {
                return false;
            }
        }
    }
    true
}

/// The text of a script. Editors and shells on Windows also write UTF-16.
pub fn text(b: Vec<u8>) -> std::io::Result<String> {
    let wide = |of: fn([u8; 2]) -> u16| String::from_utf16(&b[2..].chunks_exact(2).map(|c| of([c[0], c[1]])).collect::<Vec<_>>()).ok();
    let s = match &b[..] {
        [0xff, 0xfe, ..] => wide(u16::from_le_bytes),
        [0xfe, 0xff, ..] => wide(u16::from_be_bytes),
        _ => String::from_utf8(b).ok(),
    };
    s.ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidData, "stream did not contain valid UTF-8"))
}

#[cfg(not(windows))]
mod system {
    pub fn cores() -> usize {
        std::thread::available_parallelism().map_or(4, |n| n.get())
    }

    pub fn place() {}
}

/// The program is compiled for processors with AVX2, as Bob's Linux file is: every one from Intel since 2013 and
/// AMD since 2015, but for a few small ones. Those without it have a program of their own: `noavx` in build.py.
/// Rust's library is compiled so as well, down to what runs before `main` and what prints a line. So this runs before
/// all of it, and asks the system itself.
#[cfg(target_feature = "avx2")]
mod processor {
    use std::arch::x86_64::{__cpuid, __cpuid_count, _xgetbv};

    #[cfg(not(target_os = "macos"))]
    #[used]
    #[cfg_attr(windows, link_section = ".CRT$XCU")]
    #[cfg_attr(not(windows), link_section = ".init_array")]
    static FIRST: extern "C" fn() = check;

    #[target_feature(enable = "xsave")]
    unsafe fn saved() -> u64 {
        _xgetbv(0)
    }

    pub extern "C" fn check() {
        // AVX, FMA and OSXSAVE; AVX2, BMI1 and BMI2; the system keeps the wide registers.
        let (a, b) = (__cpuid(1).ecx, if __cpuid(0).eax >= 7 { __cpuid_count(7, 0).ebx } else { 0 });
        // SAFETY: OSXSAVE is there when that is called.
        if !(a >> 27 & a >> 28 & a >> 12 & b >> 5 & b >> 3 & b >> 8 & 1 == 1 && unsafe { saved() } & 6 == 6) {
            stop();
        }
    }

    #[cfg(windows)]
    const WORDS: &str = "error: this program needs a processor with AVX2 (Intel from 2013, AMD from 2015)\n\
                         For this one take bob-windows-x86_64-noavx.exe from https://github.com/bndrwe/bob/releases/latest\n";
    #[cfg(target_os = "linux")]
    const WORDS: &str = "error: this program needs a processor with AVX2 (Intel from 2013, AMD from 2015)\n\
                         For this one take bob-linux-x86_64-noavx from https://github.com/bndrwe/bob/releases/latest\n";
    #[cfg(target_os = "macos")]
    const WORDS: &str = "error: this program needs a processor with AVX2\n";

    #[cfg(windows)]
    fn stop() -> ! {
        #[link(name = "kernel32")]
        extern "system" {
            fn GetStdHandle(which: u32) -> *mut u8;
            fn WriteFile(file: *mut u8, from: *const u8, n: u32, done: *mut u32, over: *mut u8) -> i32;
            fn ExitProcess(code: u32) -> !;
        }
        // SAFETY: the text and `n` live through the call.
        unsafe {
            let mut n = 0;
            WriteFile(GetStdHandle(-12i32 as u32), WORDS.as_ptr(), WORDS.len() as u32, &mut n, std::ptr::null_mut());
            ExitProcess(1)
        }
    }

    #[cfg(not(windows))]
    fn stop() -> ! {
        extern "C" {
            fn write(file: i32, from: *const u8, n: usize) -> isize;
            fn _exit(code: i32) -> !;
        }
        // SAFETY: the text lives through the call.
        unsafe {
            write(2, WORDS.as_ptr(), WORDS.len());
            _exit(1)
        }
    }
}

#[cfg(windows)]
mod system {
    use std::ffi::c_void;
    use std::sync::atomic::{AtomicUsize, Ordering};

    #[repr(C)]
    struct Affinity {
        mask: usize,
        group: u16,
        unused: [u16; 3],
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetActiveProcessorGroupCount() -> u16;
        fn GetActiveProcessorCount(group: u16) -> u32;
        fn GetCurrentThread() -> *mut c_void;
        fn GetCurrentProcess() -> *mut c_void;
        fn GetFileInformationByHandleEx(file: *mut c_void, class: i32, data: *mut u64, size: u32) -> i32;
        fn GlobalMemoryStatusEx(to: *mut u64) -> i32;
        fn K32GetProcessMemoryInfo(process: *mut c_void, to: *mut usize, size: u32) -> i32;
        fn SetThreadGroupAffinity(thread: *mut c_void, to: *const Affinity, was: *mut Affinity) -> i32;
    }

    /// Different hard links have different canonical paths but the same volume and file ID.
    pub fn file_id(path: &str) -> Option<[u8; 24]> {
        use std::os::windows::{fs::OpenOptionsExt, io::AsRawHandle};
        let file = std::fs::OpenOptions::new().access_mode(0).open(path).ok()?;
        // FILE_ID_INFO: the 64-bit volume serial number and 128-bit file ID.
        let mut id = [0u64; 3];
        // SAFETY: the handle stays open and the buffer is valid for all 24 bytes.
        if unsafe { GetFileInformationByHandleEx(file.as_raw_handle(), 18, id.as_mut_ptr(), 24) } == 0 {
            return None;
        }
        let mut out = [0u8; 24];
        for (dst, src) in out.chunks_exact_mut(8).zip(id) {
            dst.copy_from_slice(&src.to_ne_bytes());
        }
        Some(out)
    }

    /// Windows keeps processors in groups of up to 64, and a program starts in one of them.
    pub fn cores() -> usize {
        // SAFETY: neither call takes a pointer.
        let (groups, all) = unsafe { (GetActiveProcessorGroupCount(), GetActiveProcessorCount(0xffff) as usize) };
        let here = std::thread::available_parallelism().map_or(4, |n| n.get());
        if groups > 1 { all.max(here) } else { here }
    }

    /// The memory that is free, and the most that the program has had, in KB.
    pub fn memory() -> (usize, usize) {
        let mut all = [0u64; 8]; // MEMORYSTATUSEX: its size, then in bytes; the third is what is free
        let mut own = [0usize; 9]; // PROCESS_MEMORY_COUNTERS: its size, then the most is the second
        all[0] = 64;
        own[0] = 72;
        // SAFETY: both structures are as large as they say, and neither call keeps a pointer.
        unsafe {
            if GlobalMemoryStatusEx(all.as_mut_ptr()) == 0 {
                all[2] = 0;
            }
            if K32GetProcessMemoryInfo(GetCurrentProcess(), own.as_mut_ptr(), 72) == 0 {
                own[1] = 0;
            }
        }
        (all[2] as usize / 1024, own[1] / 1024)
    }

    /// Puts the calling thread in one of the groups, each taking as many as it has processors.
    pub fn place() {
        static COUNT: AtomicUsize = AtomicUsize::new(0);
        let k = COUNT.fetch_add(1, Ordering::Relaxed);
        // SAFETY: `to` lives through the call, which keeps no pointer.
        unsafe {
            let groups = GetActiveProcessorGroupCount();
            if groups < 2 {
                return;
            }
            let mut k = k % (GetActiveProcessorCount(0xffff) as usize).max(1);
            for group in 0..groups {
                let n = GetActiveProcessorCount(group) as usize;
                if k < n {
                    let mask = if n >= 64 { usize::MAX } else { (1 << n) - 1 };
                    SetThreadGroupAffinity(GetCurrentThread(), &Affinity { mask, group, unused: [0; 3] }, std::ptr::null_mut());
                    return;
                }
                k -= n;
            }
        }
    }
}

/// Memory. A model is many small lists that come and go, for which the heap of the system takes several times
/// as long as the rest of the work (Windows; musl, on which the Linux program without AVX stands, a quarter longer).
/// Blocks of up to 32 KB come from lists of free ones by size here, in a set that a thread shares only with others
/// of its number modulo 64; larger blocks are the system's.
#[cfg(any(windows, target_env = "musl"))]
mod heap {
    use std::alloc::{GlobalAlloc, Layout, System};
    use std::cell::UnsafeCell;
    use std::sync::atomic::{AtomicBool, Ordering};

    const MOST: usize = 32768;
    const CHUNK: usize = 1 << 18;

    struct Lists {
        busy: AtomicBool,
        of: UnsafeCell<Free>,
    }

    struct Free {
        /// The first free block of each size; it starts with the address of the next one.
        first: [*mut u8; 41],
        /// What is left of the last chunk.
        at: *mut u8,
        left: usize,
    }

    // SAFETY: `of` is used only between taking and giving back `busy`.
    unsafe impl Sync for Lists {}

    static SETS: [Lists; 64] = [const { Lists { busy: AtomicBool::new(false), of: UnsafeCell::new(Free { first: [std::ptr::null_mut(); 41], at: std::ptr::null_mut(), left: 0 }) } }; 64];

    #[cfg(windows)]
    fn number() -> usize {
        #[link(name = "kernel32")]
        extern "system" {
            fn GetCurrentThreadId() -> u32;
        }
        // SAFETY: the call has no conditions. Threads of Windows are numbered by fours.
        (unsafe { GetCurrentThreadId() } / 4) as usize
    }

    #[cfg(not(windows))]
    fn number() -> usize {
        use std::sync::atomic::AtomicUsize;
        static NEXT: AtomicUsize = AtomicUsize::new(1);
        thread_local!(static MINE: std::cell::Cell<usize> = const { std::cell::Cell::new(0) });
        MINE.with(|m| {
            if m.get() == 0 {
                m.set(NEXT.fetch_add(1, Ordering::Relaxed));
            }
            m.get()
        })
    }

    /// The number of the smallest size that holds `n` bytes, and that size: 16 to 64 in steps of 16, then four sizes
    /// for each doubling. All are multiples of 16.
    fn class(n: usize) -> (usize, usize) {
        if n <= 64 {
            let k = n.max(1).div_ceil(16);
            return (k - 1, k * 16);
        }
        let top = (n - 1).ilog2() as usize;
        let step = 1 << (top - 2);
        let k = (n - 1 - (1 << top)) / step;
        ((top - 6) * 4 + k + 4, (1 << top) + (k + 1) * step)
    }

    fn with<R>(f: impl FnOnce(&mut Free) -> R) -> R {
        let set = &SETS[number() % 64];
        while set.busy.compare_exchange_weak(false, true, Ordering::Acquire, Ordering::Relaxed).is_err() {
            std::thread::yield_now();
        }
        // SAFETY: `busy` is ours.
        let r = f(unsafe { &mut *set.of.get() });
        set.busy.store(false, Ordering::Release);
        r
    }

    fn small(l: &Layout) -> bool {
        l.size() <= MOST && l.align() <= 16
    }

    struct Memory;

    // SAFETY: a block goes back to the list of the size it was cut to, which `class` gives again from its layout. All
    // blocks are cut at multiples of 16 from chunks aligned to 16.
    unsafe impl GlobalAlloc for Memory {
        #[inline(never)]
        unsafe fn alloc(&self, l: Layout) -> *mut u8 {
            if !small(&l) {
                return System.alloc(l);
            }
            let (k, size) = class(l.size());
            with(|f| {
                let p = f.first[k];
                if !p.is_null() {
                    f.first[k] = *(p as *const *mut u8);
                    return p;
                }
                if f.left < size {
                    let p = System.alloc(Layout::from_size_align_unchecked(CHUNK, 16));
                    if p.is_null() {
                        return p;
                    }
                    (f.at, f.left) = (p, CHUNK);
                }
                let p = f.at;
                (f.at, f.left) = (p.add(size), f.left - size);
                p
            })
        }

        #[inline(never)]
        unsafe fn dealloc(&self, p: *mut u8, l: Layout) {
            if !small(&l) {
                return System.dealloc(p, l);
            }
            let k = class(l.size()).0;
            with(|f| {
                *(p as *mut *mut u8) = f.first[k];
                f.first[k] = p;
            })
        }

        #[inline(never)]
        unsafe fn realloc(&self, p: *mut u8, l: Layout, n: usize) -> *mut u8 {
            let new = Layout::from_size_align_unchecked(n, l.align());
            match (small(&l), small(&new)) {
                (false, false) => return System.realloc(p, l, n),
                (true, true) if class(l.size()).0 == class(n).0 => return p,
                _ => {}
            }
            let q = self.alloc(new);
            if !q.is_null() {
                std::ptr::copy_nonoverlapping(p, q, l.size().min(n));
                self.dealloc(p, l);
            }
            q
        }
    }

    #[global_allocator]
    static MEMORY: Memory = Memory;
}
