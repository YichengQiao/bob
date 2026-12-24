# Bob 1.2.1 on a GeForce RTX 4090 Laptop GPU

These are the two unmodified archives from `bob-gpu check` on the same laptop, using the [published 1.2.1 executables](https://github.com/Bndrwe/bob/releases/tag/v1.2.1). Each contains report.txt and the individual render logs.

| Platform | Report | Result |
| --- | --- | --- |
| Windows 11 x64 | [windows.zip](windows.zip) | Passed |
| Ubuntu 24.04.1 under WSL 2 | [wsl2.zip](wsl2.zip) | Passed |

Both runs used the 16 GB laptop GPU with NVIDIA driver 596.58. Bob reported CUDA 13.2. The 15 scene comparisons, the additional 4K cut, and the three repeatability checks agreed at the precision printed in both reports. Other work was running during the tests, so the timings are incidental.
