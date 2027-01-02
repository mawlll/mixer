# Changelog

Versions follow [Semantic Versioning](https://semver.org): the first number changes when old projects or settings need a manual step, the second for new features, the third for fixes.

## [1.4.0] - 2027-01-02

The project archive is upgraded at the first start, after a copy of it is saved. To go back to 1.3.0 that copy has to be restored first.

### Added
- Console: the preview now goes through final loudness, limiter, 4x oversampled saturation and reference matching, like the rendered file. "Finale" switches them off. Loudness is estimated on the section you are playing until a render of the same settings exists.
- Master: limiter in three bands, so a kick no longer ducks the rest. New automatic mixes use it; saved versions keep the single band.
- Master: fade in and fade out.
- Buses: mute and solo.
- Compressor: can be driven by another track ("Comandato da").
- Equalizer: every band can move by itself when the sound passes a threshold.
- Automatic mix: close microphones on drums and bass are brought in time with the overheads, only when the delay is measured with certainty.
- Disc: order, pauses and levels for the songs of a project. Gives a CD image with its CUE sheet, or one numbered file per song.
- Export: WAV at 44.1 kHz, 16 bit.
- Daily safety copy of projects, versions and mixes, with restore. Optionally the audio too, on another disk (`MIXAGGIO_COPIE_HOST`).

## [1.3.0] - 2027-01-02

### Added
- Console: "Mono" and "−20 dB" change only what you hear, never the mix.
- Console, master: left/right correlation meter and loudness since playback started ("Intero"), next to the 3-second value.
- Console meters: peak hold, and a red strip that shows how much the compressor of each channel takes away. Green now ends at −18 dB, yellow at 0.
- Console on a phone, upright or sideways: one part at a time (Fader, Canale, Onda), a row with the meters of all channels, play always in reach.

### Changed
- Console: processors are grouped in the order of the signal (Ingresso, EQ, Dinamica, Mandate, or Uscita on the master), and a dot shows which groups are in use. Everything fits one screen on laptops and tablets too.
- Compressor: the curve sits in its own square, with level and reduction scrolling beside it.
- Light theme: meters keep a dark background, like the graphs.
- Jobs page: shows the last 12 finished jobs, the others on request.

### Fixed
- Console on tablets and sideways phones: equalizer and processors ran off the right edge.
- Phone: the last item of the top menu was cut off.

## [1.2.0] - 2026-12-31

### Added
- Compare: while it plays, the "Originale" and "Mix" buttons switch between the two instantly, without stopping (keys O and M). "Mix" is the last version picked in the list, or the latest automatic mix if none was picked.
- Compare: "Differenza" plays only what the chosen mix changed (mix minus original, at matched loudness). It needs a song with a whole original recording, and stays out of blind listening.

## [1.1.1] - 2026-12-29

### Fixed
- Bridge on Linux: a built-in microphone can give a full-volume burst while it powers up. The first 0.1 seconds of a recording are now silent; nothing is shifted.
- Console: after "Dividi sinistra e destra" the two new tracks did not show up, and the next save made them play on top of the original.
- Preview: after a failed download some tracks stayed silent until the page was reloaded; a track unmuted while loading stayed silent too.
- Console: "Salva ed esci" now says why when saving fails; arrow keys move the listening volume; "Annulla" after resetting a channel only undoes the reset.
- Uploads: an empty file no longer blocks the ones after it; pausing and resuming while the network is down no longer ends in an error; the same file sent from home and from the internet at once can no longer leave a hole.
- Converter: a file just uploaded stays selected, uploads survive changing page and can be resumed, expired files are marked.
- Record: the same error twice in a row is shown twice; a level check left open by a closed page ends by itself; an old command no longer opens the microphone when the bridge restarts.
- Bridge: a recording finished while another is being sent is sent too; the Windows installer repairs a half-made environment.
- The page reconnects by itself after the server restarts.
- Song proposals and converted files no longer disappear after 500 jobs; cleaning noise from a long sample no longer runs out of memory.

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
