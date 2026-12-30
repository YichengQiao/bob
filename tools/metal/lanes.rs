//! Stable Rust subset of the lane operations used by the CPU renderer, its random numbers and the search in names.
//! Keep lane order, comparisons (including NaNs) and mask bits identical to std::simd.
#![allow(non_camel_case_types)]
use std::array::from_fn;
use std::ops::{Add, AddAssign, BitAnd, BitOr, BitXor, BitXorAssign, Div, Mul, MulAssign, Neg, Not, Shl, Shr, Sub, SubAssign};

pub(crate) type f32x4 = Lanes<4, f32>;
pub(crate) type f32x8 = Lanes<8, f32>;
pub(crate) type f64x2 = Lanes<2>;
pub(crate) type f64x4 = Lanes<4>;
/// Its sums and products wrap, as the build has no overflow checks (`-O` without `-C overflow-checks`).
pub(crate) type u32x8 = Lanes<8, u32>;
pub(crate) type u8x32 = Lanes<32, u8>;

#[derive(Clone, Copy)]
pub(crate) struct Lanes<const N: usize, T = f64>([T; N]);

#[derive(Clone, Copy)]
pub(crate) struct Mask<const N: usize>([bool; N]);

impl<const N: usize> Lanes<N> {
    pub(crate) fn abs(self) -> Self { Self(self.0.map(f64::abs)) }
    pub(crate) fn sqrt(self) -> Self { Self(self.0.map(f64::sqrt)) }
    pub(crate) fn floor(self) -> Self { Self(self.0.map(f64::floor)) }
}

impl<const N: usize> Lanes<N, f32> {
    pub(crate) fn abs(self) -> Self { Self(self.0.map(f32::abs)) }
    pub(crate) fn sqrt(self) -> Self { Self(self.0.map(f32::sqrt)) }
    pub(crate) fn reduce_sum(self) -> f32 { self.0.iter().fold(-0.0, |sum, x| sum + x) }
}

impl<const N: usize, T: Copy + PartialOrd> Lanes<N, T> {
    pub(crate) fn splat(x: T) -> Self { Self([x; N]) }
    pub(crate) fn from_array(xs: [T; N]) -> Self { Self(xs) }
    pub(crate) fn to_array(self) -> [T; N] { self.0 }
    pub(crate) fn simd_eq(self, b: Self) -> Mask<N> { Mask(from_fn(|i| self.0[i] == b.0[i])) }
    pub(crate) fn simd_ne(self, b: Self) -> Mask<N> { Mask(from_fn(|i| self.0[i] != b.0[i])) }
    pub(crate) fn simd_lt(self, b: Self) -> Mask<N> { Mask(from_fn(|i| self.0[i] < b.0[i])) }
    pub(crate) fn simd_le(self, b: Self) -> Mask<N> { Mask(from_fn(|i| self.0[i] <= b.0[i])) }
    pub(crate) fn simd_gt(self, b: Self) -> Mask<N> { b.simd_lt(self) }
    pub(crate) fn simd_ge(self, b: Self) -> Mask<N> { b.simd_le(self) }
}

impl<const N: usize> Mask<N> {
    pub(crate) fn any(self) -> bool { self.0.contains(&true) }
    pub(crate) fn to_bitmask(self) -> u64 {
        self.0.iter().enumerate().fold(0, |bits, (i, &v)| bits | ((v as u64) << i))
    }
    pub(crate) fn select<T: Copy>(self, yes: Lanes<N, T>, no: Lanes<N, T>) -> Lanes<N, T> {
        Lanes(from_fn(|i| if self.0[i] { yes.0[i] } else { no.0[i] }))
    }
}

/// The lanes of `a` in the order of `at`.
pub(crate) fn swizzle<const N: usize, T: Copy>(a: Lanes<N, T>, at: [usize; N]) -> Lanes<N, T> {
    Lanes(at.map(|i| a.0[i]))
}

/// The same of `a` and, from `N` on, `b`.
pub(crate) fn swizzle_two<const N: usize, T: Copy>(a: Lanes<N, T>, b: Lanes<N, T>, at: [usize; N]) -> Lanes<N, T> {
    Lanes(at.map(|i| if i < N { a.0[i] } else { b.0[i - N] }))
}

/// A lock as Rattle has it: nothing is left locked by a thread that panicked.
pub(crate) struct Mutex<T>(std::sync::Mutex<T>);

impl<T> Mutex<T> {
    pub(crate) fn new(x: T) -> Self { Self(std::sync::Mutex::new(x)) }
    pub(crate) fn lock(&self) -> std::sync::MutexGuard<'_, T> { self.0.lock().unwrap() }
    pub(crate) fn into_inner(self) -> T { self.0.into_inner().unwrap() }
}

macro_rules! binary {
    ($ty:ident, $trait:ident, $method:ident, $op:tt) => {
        impl<const N: usize, T: Copy + $trait<Output = T>> $trait for $ty<N, T> {
            type Output = Self;
            fn $method(self, b: Self) -> Self { Self(from_fn(|i| self.0[i] $op b.0[i])) }
        }
    };
}
binary!(Lanes, Add, add, +);
binary!(Lanes, Sub, sub, -);
binary!(Lanes, Mul, mul, *);
binary!(Lanes, Div, div, /);
binary!(Lanes, BitAnd, bitand, &);
binary!(Lanes, BitOr, bitor, |);
binary!(Lanes, BitXor, bitxor, ^);
binary!(Lanes, Shl, shl, <<);
binary!(Lanes, Shr, shr, >>);

macro_rules! assign {
    ($trait:ident, $method:ident, $of:ident, $op:tt) => {
        impl<const N: usize, T: Copy + $of<Output = T>> $trait for Lanes<N, T> {
            fn $method(&mut self, b: Self) { *self = *self $op b; }
        }
    };
}
assign!(AddAssign, add_assign, Add, +);
assign!(SubAssign, sub_assign, Sub, -);
assign!(MulAssign, mul_assign, Mul, *);
assign!(BitXorAssign, bitxor_assign, BitXor, ^);

impl<const N: usize> BitAnd for Mask<N> {
    type Output = Self;
    fn bitand(self, b: Self) -> Self { Self(from_fn(|i| self.0[i] & b.0[i])) }
}

impl<const N: usize, T: Neg<Output = T>> Neg for Lanes<N, T> {
    type Output = Self;
    fn neg(self) -> Self { Self(self.0.map(|v| -v)) }
}

impl<const N: usize> Not for Mask<N> {
    type Output = Self;
    fn not(self) -> Self { Self(self.0.map(|v| !v)) }
}
