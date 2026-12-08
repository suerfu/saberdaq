# saberdaq

*saberdaq* is a Linux library to be used with *polaris* program. The *saberdaq* module is loaded by the *polaris* executable at runtime and is designed to provide DAQ functionalities related to configuring and reading data from CAEN analog-to-digital converter (ADC) cards and FPGA programmable logic boards and storing them in either raw or HDF5 binary format. 

*saberdaq* was originally developed as the DAQ program of the *SABRE* NaI(Tl) dark matter experiment. Currently, *saberdaq* runs only on Linux operating system and has hardware implementations of *V1720* and *V1495* only.

NOTE: if this program is used in your experiment, please also cite the following work: [Suerfu, B., 2018. Polaris: a general-purpose, modular data acquisition framework. Journal of Instrumentation, 13(12), p.T12004](https://iopscience.iop.org/article/10.1088/1748-0221/13/12/T12004).

# Installation

saberdaq package depends on:
- [polaris](https://github.com/suerfu/polaris)
- [CAENVMElib](https://www.caen.it/download/?filter=CAENVMELib%20Library)
- [H5CPP](https://www.hdfgroup.org/download-hdf5/source-code/)
  - it is recommended to build HDF5 from source, with `-DHDF5_BUILD_CPP_LIB:BOOL=ON` option to enable C++ support
- Python 3 with numpy and matplotlib for the real-time monitor and the event viewer, plus h5py
  to open HDF5 files in the viewer (`pip install numpy matplotlib h5py`)

ROOT is no longer needed: the real-time graphics are Python programs (see below).

## Building

polaris 1.1.3 or newer (with TOML configuration support) must be installed first, e.g. with
`cmake --install` from the polaris build directory. Then, from the saberdaq directory:

```
cmake -S . -B build                 # add -DCMAKE_PREFIX_PATH=<polaris prefix> if polaris is not
                                    # in a standard location, and -DSABERDAQ_HDF5_ROOT=<HDF5 prefix>
                                    # if HDF5 is not in /usr/local/HDF_Group/HDF5/1.14.6
cmake --build build -j
```

The library is written to `lib/libsaberdaq.so`, which is where the configuration files in
`cfg/` load it from, so polaris must be started from the saberdaq directory. After upgrading
polaris, rebuild saberdaq: a library built against an older polaris will not load.

The build also compiles the H5FileManager examples (`h5manager/test/`, disable with
`-DSABERDAQ_BUILD_EXAMPLES=OFF`). `ctest --test-dir build` runs them together with the
Python tests of the monitor/viewer package. h5manager can also be built on its own, which
needs only HDF5:

```
cmake -S h5manager -B h5manager/build && cmake --build h5manager/build
```

`sudo cmake --install build` additionally installs the library and headers, and puts
`saberdaq-monitor.py`, `saberdaq-viewer.py` and `saberdaq-fft.py` in the system `bin` directory.

# Configuration

The configuration files in `cfg/` use the TOML format of polaris. To make a new one, start
from **`cfg/v1720.toml`**: a template that lists every parameter saberdaq reads (VME
connections, V1720 boards and channels, V1495 logic trigger, periodic trigger, recorder, live
stream) with comments explaining each of them:

```
cp cfg/v1720.toml cfg/my_setup.toml      # then edit addresses, channels, thresholds, ...
polaris --cfg cfg/my_setup.toml --output run.hdf5 -t 600
```

Modules are tables under `[module]`; board and channel settings are sub-tables. Indentation
has no meaning in TOML; the files are indented to show the hierarchy:

```
[module.daq]
    lib = "./lib/libsaberdaq.so"
    fcn = "SaberDAQ"
    enable = true
    next_module = "recorder"

    [module.daq.board0]
        address = 0xEE000000
        pre_trigger_window_us = 1
        ...

        [module.daq.board0.channel0]
            label = "NaI-anode"
            threshold = 3950
```

Defaults that apply to every board or channel go in tables named `"board*"` and `"channel*"`
(the quotes are required in TOML because of the `*`).

Old `.cfg` files can be converted with `tools/cfg2toml.py` of polaris:

```
python3 <polaris>/tools/cfg2toml.py old.cfg          # writes old.toml and checks the result
```

The converter warns about syntax errors that the old parser silently accepted. One such case
was in `nai_muveto.cfg`: a missing comma after `threshold : 4040` made the old parser ignore
the following `time_cross_threshold : 0`. In `nai_muveto.toml` this setting now takes effect.

# Running

```
polaris --cfg cfg/NaI_gui.toml --output run001.hdf5 -e 10000 --comment "Na-22 source"
```

## Real-time monitor

The `SaberGraphics` module no longer opens a window. Instead it serves the events passing
through it on a TCP port, and any number of Python viewers can connect to it, also while data
taking is already running. Its settings:

```
[module.graphics]
lib = "./lib/libsaberdaq.so"
fcn = "SaberGraphics"
next_module = "daq"
port = 6510                 # TCP port of the live stream
bind = "127.0.0.1"          # "0.0.0.0" to allow viewers on other computers
update_interval = 0.2       # at most one event per viewer every 0.2 s
```

Sending events to viewers never slows down data taking: a slow viewer simply gets fewer events.

Start the monitor in another terminal:

```
python3 python/saberdaq-monitor.py --config cfg/NaI_gui.toml    # port from the config
python3 python/saberdaq-monitor.py --host daqpc --port 6510      # from another computer
```

It shows the latest waveform of one channel with its baseline and pulse region, and running
histograms of pulse amplitude and integral. Keys: `c`/`C` next/previous channel, `b`/`B`
board, space pause, `r` reset histograms, `l` log scale, `s` save PNG, `q` quit.

## Event viewer

`saberdaq-viewer.py` shows events one at a time, from an HDF5 file or from the live stream:

```
python3 python/saberdaq-viewer.py run001.hdf5                  # browse a file
python3 python/saberdaq-viewer.py run001.hdf5 --event 120 --channel 0:1
python3 python/saberdaq-viewer.py --live localhost:6510        # follow the running DAQ
python3 python/saberdaq-viewer.py --live --log                 # pulse height on a log scale
python3 python/saberdaq-viewer.py run001.hdf5 --event 5 --save ev5.png   # no window
```

The plot shows the waveform with:
- the running integral of the baseline-subtracted pulse, as a second line with its own y axis
  on the right,
- the baseline and its window, the trigger position and the channel's trigger threshold,
- the pulse region, and markers for the maximum and minimum.

With "log pulse height" (key `l`, or `--log`) the y axis shows instead the pulse height, the
signal above the baseline in the direction of the pulse (baseline − ADC for negative pulses), on
a logarithmic scale from 0.5 count. Small pulses, the pulse threshold, the trigger threshold and
the baseline rms, and the tail of large pulses are then all visible together; samples at or
below the baseline leave gaps. The integral stays on a linear axis.

The panel on the right lists the event information (counter, trigger time tag, time), the
trigger rate and the pulse analysis.

The trigger rate is computed from the board's event counter and trigger time tag (125 MHz),
so it counts every trigger, also those the live stream does not send (it sends at most one
event per `update_interval`). Live, it is averaged over the last 5 s (`--rate-window`), and the
rate of events received by the viewer is shown below it; for a file, it is computed from the
50 events before and after the one shown. Intervals in which the time tag may have wrapped
around more than once (over 8.6 s between two events received, e.g. a pause) are left out, so
this is the rate while triggering.

The pulse analysis includes:
- baseline mean and rms,
- raw maximum and minimum with their times,
- amplitude and peak time,
- integral over the pulse region and over the whole waveform,
- 10–90% rise time, 90–10% fall time and mean time,
- whether the waveform saturated.

To navigate, use the buttons or the arrow keys (`←`/`→` event, `↑`/`↓` channel). `Home`/`End`
go to the first and last event, and `b` toggles baseline subtraction, `i` the integral, `t`
µs/ns, `l` the log pulse height, `f` following the live stream and `s` saves a PNG. In live mode the last 500 events are
kept and can be browsed. The pulse finding threshold is `--nsigma` times the baseline rms
(default 5).

The analysis code is in the `saberview` package (`python/saberview`), which can also be used
from notebooks:

```python
import sys; sys.path.insert(0, "python")
from saberview.h5file import H5EventFile
from saberview.pulse import analyze
f = H5EventFile("run001.hdf5")
w = f[0].get(0, 0)                  # event 0, board 0, channel 0
p = analyze(w.samples, w.sampling_ns, w.pre_trigger, w.polarity)
print(p.amplitude, p.integral, p.rise_time)
```

Tests: `python3 python/test_saberview.py`.

## Frequency spectrum (FFT)

`saberdaq-fft.py` computes the noise spectrum of each channel: the FFT of every event (Hann
window, mean subtracted), averaged over the events. The result is the one-sided amplitude
spectral density in ADC counts/√Hz (`--psd`: power in ADC²/Hz), normalised so that the
integral of the PSD equals the variance of the waveform. Use runs without pulses, e.g.
`cfg/Baseline.toml` with the periodic trigger, for a pure noise spectrum.

```
python3 python/saberdaq-fft.py run001.hdf5 > spectrum.txt          # table on stdout
python3 python/saberdaq-fft.py run001.hdf5 --plot                  # plot on screen
python3 python/saberdaq-fft.py a.hdf5 b.hdf5 --plot -c 0:0         # compare runs on one canvas
python3 python/saberdaq-fft.py run001.hdf5 -c NaI-anode -n 500 --plot --logx
python3 python/saberdaq-fft.py run001.hdf5 --segment 4096 --plot   # Welch: average 4096-sample segments
python3 python/saberdaq-fft.py a.hdf5 b.hdf5 --save fft.png        # image file, no window
```

The table has the frequency in Hz in the first column and one column per file and channel;
the header lines (starting with `#`) say which column is which. Channels are selected with
`-c` as `board:channel`, a channel number of board 0, or a label, and `-c` can be repeated.
`--segment N` trades frequency resolution for less noise in long traces.

## Simulation without hardware

The `SaberSimDAQ` module generates V1720-format events with NaI-like pulses. It takes the same
board configuration as `SaberDAQ`, so the recorder, the monitor and the viewer can be tried
without a VME crate:

```
polaris --cfg cfg/sim_gui.toml --output sim.hdf5 -e 1000
```

The pulse shape and rate are set in `[module.daq.simulation]` (rate, baseline, noise,
decay_ns, rise_ns, polarity, peak_amplitude, peak_fraction, seed).

# Format of output HDF5 file

In the output HDF5 file, each ADC board will correspond to one group. For CAEN V1720 ADC board, each board (group) will have a number of enabled channels

## Global Level

* version : [string] current version is 2.0.0
* comment : [string] a user comment string appended for this run, describing run setup, purposes, etc.
* config : [string] polaris configuration file used for this data taking
* timestamp : [uint32] timestamp at the start of DAQ
* timestamp_end : [uint32] timestamp at the end of DAQ
* nb_adc_board : [uint] number of ADC boards enabled

The configuration of each ADC board is stored under groups named "adc_x", where x is board index (0,1,...).

## ADC Board Level

**Board configuration:**
* board_address : [uint32] 32-bit VME address of the ADC board
* board_fw_version : [uint32] ROC firmware and release date of the ADC board encoded in a single 32-bit integer
  * **to be impelemented soon**
* board_index : [uint32] ID/index of this board.
* board_model : [string] fixed to be "CAEN_V1270"
* board_run_mode : [string] how the DAQ is started (REGISTER or FIRST_TRIGGER)
* board_sampling_rate : [float] in Hz, fixed to be 250 MHz
* buffer_code : [uint32] buffer code used to configure memory in the run

**Channel configuration:**
* channel_enable_mask : [uint32] channel enable mask
* channel_nb_enabled : [uint32] number of channels enabled
- channel_index	: [array of uint32] list of ADC channel indices ([0-7]) enabled and recorded
- channel_label : [array of string] name, etc. assigned to the channel, empty if not specified
- channel_DAC : [array of uint32] array of DAC for enabled channels (about 30k for 0V offset, higher value for lower offset)
- channel_trigger_loc_enable : [array of bool] whether local trigger is enabled for this channel
- channel_trigger_fp_loc_out : [array of bool] whether local trigger will cause front-panel trigger out to go active
- channel_threshold : [array of uint32] threshold of local trigger
- channel_tx_threshold : [array of uint32] minimum time across threshold

**Event configuration:**
* nb_events : [uint32] number of events recorded in the run
* nb_samples : [uint32] number of ADC samples in a waveform
* nb_pre_trigger_sample : [uint32] number of ADC samples before trigger
* nb_post_trigger_sample : [uint32] number of ADC samples after trigger

**Trigger configuration:**
* trigger_polarity : [bool using int] true / 1 if trigger is issued over threshold
* trigger_ext_enable : [bool using int] external trigger enabled or not, 0 for false, 1 for true
* trigger_sw_enable : [bool using int] software trigger enabled or not
* trigger_loc_enable : [uint32] local trigger enabled or not
* trigger_fp_ext_out : [bool using int] frontpanel output of external trigger
* trigger_fp_sw_out : [bool using int] frontpanel output of software trigger
* trigger_fp_loc_out : [uint32] frontpanel output of local trigger, with the first 8 bit corresponding to each channel
* trigger_overlap : [bool using int] if true, another trigger will be issued even within an acquisition window
  * **currently this feature is not yet supported (should always be false when running DAQ program)**
  * The first 8 bits correspond to each channel. This information is later duplicated at channel level.
* trigger_coin_level : [uint32] number of minimum channels needed for majority coincidence
* trigger_coin_window : [uint32] majority coincidence window in clock cycles
 
**Front-panel configuration:**
* logic_TTL : [bool using int] true - TTL, false - NIM
* logic_LVDS : [bool using int] if true, trigger status will be reflected at the low-voltage differential signal interface

## Event Level

Actual events are under each ADC board group (/adc_0, /adc_1, ...), and accessed by `event_id`.

* event_xxx : [matrix of uint16] actual waveforms, as a matrix of nb_channel_enabled x nb_sample
  * each event is accessed as **file['/adc_0/event_xxx']** or **file['adc_0']['event_xxx']**
  * each event contains the following attributes
* index : [uint64] event index, which is continuous and starts from 0
* counter : [uint64] event ID/counter obtained from the ADC board, includes missing trigger
* trigger_time_tag : [uint32] time tag when trigger condition is met. It is counted with nb of trigger clock cycles (125 MHz for CAEN V1720).
* timestamp : [uint32] Linux timestamp in second obtained from the PC when the data is read out

## Trigger Board Level

Group logic_trigger (FPGA) contains the following:

* enable : [bool] true if FPGA logical trigger is enabled and used
  * **Note: if this field is false, the following information will NOT be recorded**
* version : [string] 1.0.0
* vme_address : [uint32]
* mode : [string] crystal, veto, liquid_scintillator or calibration

* crystal_gate_length : [uint32]
* veto_gate_length : [uint32]

* dead_time : [uint32]
* veto_time : [uint32]
 
* crystal_retrigger : [uint32]
* veto_retrigger : [uint32]
* veto_mask : [uint32]
* veto_majority_level : [uint32]

* trigger_delay : [uint32]
* trigger_duration : [uint32]
