// One set of kernels as ordinary C++, for standin.rs. STANDIN is the name of the function to make.
#include "kernels.cpp"

// One group of 64 lanes of a kernel: its number is that in KERNELS of bridge.rs.
extern "C" void STANDIN(unsigned number, const void *job, unsigned x, unsigned y) {
    typedef void (*Kernel)(const Job &, uint, uint2);
    static const Kernel all[] = {bob_trace, bob_prepare, bob_paint, bob_filter, bob_resolve, bob_bloom_start, bob_bloom_pass,
                                 bob_finish, bob_moment,
#ifdef BOB_AIR
                                 bob_flakes, bob_strew, bob_fall
#endif
    };
    for (uint lane = 0; lane < 64; ++lane) all[number](*(const Job *)job, lane, uint2(x, y));
}
