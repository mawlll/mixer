# Changelog

Versions follow [Semantic Versioning](https://semver.org): the first number changes when old projects or settings need a manual step, the second for new features, the third for fixes.

## [1.1.0] - 2026-12-29

### Added
- Songs up to 24 hours: the 20-minute limit is gone. Long songs work from disk, and WAV files over 4 GB are written as RF64.
- The audio bridge runs on Linux and Mac too, installed with `ponte/installa.sh`.
- Compressor: "Ascolta da", so that the kick drum does not push down everything else.
- Console: unsaved changes survive a closed browser.
- Record: shows how many minutes are left, and where the signal had gaps.
- Warnings for a muted or much quieter channel, and for a track that looks polarity-inverted.
- Automated checks: the studio on Linux with Docker and with Podman, the bridge on Linux and on Intel and Apple Silicon Macs.
- This changelog, and the version number in Settings and on the site.

### Changed
- The automatic mix keeps mono tracks at the right level and sets the de-esser from what the voice sounds like after its compressor.
- The final limiter no longer wobbles on low bass notes.
- "Volume uniforme" in the converter: a mono file that stays mono is set to -19 LUFS.

### Fixed
- Voice cleaning cut the last syllable before a pause.
- Preview and comparison clicked when the loop started again.
- Alignment of a short piece between two pauses.
- Bridge: gaps in the signal that the driver reports as missing data are now counted, and on Mac and Linux a larger buffer makes them rarer.
- Bridge: an interface unplugged while recording is noticed, and what was recorded is kept.
- Bridge: a recording interrupted by a crash keeps its last seconds; one rejected file no longer blocks the others.

## [1.0.0] - 2026-12-29

First public version: cut, multitrack, console, separation and cleaning, automatic mix, comparison, recording from audio interfaces, converter, export.
