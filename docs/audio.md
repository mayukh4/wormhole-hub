# Audio (experimental)

The Audio tab controls sound on the machine:

- **Now playing:** play, pause, next and previous for any [MPRIS](https://specifications.freedesktop.org/mpris-spec/latest/)
  player, through `playerctl`: Spotify, [spotifyd](https://github.com/Spotifyd/spotifyd),
  [ncspot](https://github.com/hrkfdn/ncspot), mpv (with mpv-mpris), VLC, Rhythmbox, and browser tabs.
- **Output:** pick the speaker and volume. PipeWire (`wpctl`) or PulseAudio (`pactl`).
- **Bluetooth:** scan, pair and connect speakers and headphones (`bluetoothctl`).

Turn it on with `--audio` or `wormhole enable audio`.

## Recipes

- **Spotify Connect speaker:** run `spotifyd` as a user service. The machine shows up in the Spotify app; Wormhole
  shows what's playing and controls it.
- **AirPlay speakers:** with PipeWire, run `pactl load-module module-raop-discover` (or add
  `libpipewire-module-raop-discover` to your PipeWire config). AirPlay speakers appear under Output.
- **Bluetooth speaker:** put it in pairing mode, press **Scan**, then **Pair**. Choose it under Output.

Experimental: it is tested with PipeWire and bluez. Reports and fixes are welcome.
