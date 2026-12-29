# Third-party software

Mixer is free software (GPL-3.0-or-later, see `LICENSE`). This repository contains none of the software below: it is downloaded from its own source when you build the images or install the bridge, and each item keeps its own license.

## Worker image

| Software | Used for | License |
|---|---|---|
| [FFmpeg](https://ffmpeg.org) (Debian package) | reading and writing audio files | GPL-2.0-or-later as built by Debian |
| [Demucs](https://github.com/adefossez/demucs) and its pretrained models | separating the parts | MIT (code); the models are downloaded from the authors' server |
| [DeepFilterNet](https://github.com/Rikorose/DeepFilterNet) | noise removal | MIT or Apache-2.0 |
| [matchering](https://github.com/sergree/matchering) | installed, not used by the current engine | GPL-3.0 |
| [PyTorch](https://pytorch.org) | running Demucs | BSD-3-Clause and others |
| [NumPy](https://numpy.org), [SciPy](https://scipy.org), [pandas](https://pandas.pydata.org), [statsmodels](https://www.statsmodels.org) | signal processing | BSD-3-Clause and others |
| [Numba](https://numba.pydata.org), llvmlite | fast loops | BSD-2-Clause, Apache-2.0 with LLVM exception |
| [soundfile](https://github.com/bastibe/python-soundfile) (libsndfile) | audio files | BSD-3-Clause (LGPL-2.1-or-later) |
| [soxr](https://github.com/dofuuz/python-soxr) | resampling | LGPL-2.1-or-later |
| [pyloudnorm](https://github.com/csteinmetz1/pyloudnorm), julius, einops, formulaic, interface_meta, narwhals, filelock, PyYAML, cffi | loudness and support | MIT, MIT-0 |
| resampy | resampling | ISC |
| tqdm | support | MPL-2.0 and MIT |
| safetensors, tzdata, packaging | support | Apache-2.0 (packaging also BSD-2-Clause) |
| Jinja2, MarkupSafe, fsspec, mpmath, networkx, patsy, pycparser, python-dateutil, SymPy, wrapt | support | BSD |
| typing_extensions | support | PSF-2.0 |

## Panel image

| Software | License |
|---|---|
| [Starlette](https://www.starlette.io), [Uvicorn](https://www.uvicorn.org), click, idna | BSD-3-Clause |
| anyio, h11 | MIT |
| typing_extensions | PSF-2.0 |

Both images are built on the official [Python](https://www.python.org) images (PSF-2.0, Debian packages under their own licenses).

## Audio bridge

| Software | License |
|---|---|
| [python-sounddevice](https://python-sounddevice.readthedocs.io) | MIT |
| [PortAudio](https://www.portaudio.com) (inside the sounddevice package) | MIT |
| [ASIO SDK](https://github.com/audiosdk/asio) (compiled into that PortAudio) | GPL-3.0 or Steinberg's own license |
| cffi, pycparser | MIT-0, BSD-3-Clause |

## Website

[nginx](https://nginx.org) (BSD-2-Clause), from the `nginx-unprivileged` image (Apache-2.0).

No code was copied from other audio programs.
