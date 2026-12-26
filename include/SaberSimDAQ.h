// SaberSimDAQ: polaris DAQ module that simulates CAEN V1720 events without hardware.
// See the class documentation below for its configuration.

#ifndef SABERSIMDAQ_H
#define SABERSIMDAQ_H 1

#include "plrsStateMachine.h"
#include "plrsBackoff.h"
#include "SaberDAQData.h"
#include "CAENV1720Parameter.h"

#include <chrono>
#include <random>
#include <vector>


/// SaberSimDAQ produces simulated CAEN V1720 events without any hardware.
///
/// It reads the same [module.<name>.boardN] configuration as SaberDAQ and fills events with
/// NaI(Tl)-like scintillation pulses plus noise, using exactly the data format of the real
/// digitizer. Use it to try the recorders, the live monitor and the event viewer offline,
/// e.g. with cfg/sim_gui.toml.
///
/// Extra settings in [module.<name>.simulation] (all optional):
///   rate           = 50        events per second
///   baseline       = 3980      ADC counts
///   noise          = 1.5       RMS noise in ADC counts
///   decay_ns       = 250       scintillation decay time
///   rise_ns        = 15        rise time constant (must differ from decay_ns)
///   polarity       = -1        -1: negative pulses (PMT anode), +1: positive
///   peak_amplitude = 600       amplitude of the photo-peak line (ADC counts)
///   peak_fraction  = 0.3       fraction of events in the photo peak, the rest is a falling continuum
///   seed           = 0         random seed (0: different every run)
/// The first enabled channel of each board gets the pulse; other enabled channels get 10%
/// cross-talk of it.
///
/// Data flow is the same as SaberDAQ: NBUFF buffers, one template event sent to next_module
/// at configuration, and an empty end-of-run event after the run.
class SaberSimDAQ : public plrsStateMachine {

public:

    SaberSimDAQ(plrsController* c);

    /// Deletes the buffers still queued in this module's FIFO.
    ~SaberSimDAQ();

protected:

    /// Reads the simulation and board settings and allocates the data buffers. Sets ERROR if
    /// no usable board is configured.
    void Configure();

    /// Deletes the buffers still queued in this module's FIFO.
    void Deconfigure();

    /// Called repeatedly during the run: produces at most one event, paced to `rate`.
    void Run();

    /// Sends the end-of-run event downstream.
    void PostRun();

private:

    plrsBackoff no_buffer;  ///< waits a little longer each time no free buffer is available

    /// Returns the ID of the module to send data to (next_module, or next); loop-back to this
    /// module if missing or invalid. The result is cached.
    int GetNextModuleID();

    /// Deletes all buffers in this module's FIFO.
    void FreeBuffers();

    /// Fills the raw data of every board with one simulated event (header words and samples).
    void Fill(SaberDAQData* data);

    static const int NBUFF = 64;    ///< number of data buffers circulating between the modules

    int next_addr;      ///< cached ID of the next module; -1 if not yet determined

    std::vector<CAENV1720Parameter> param_adc;

    uint64_t event_counter;

    uint64_t total_event_number;    ///< stop after this many events; 0 = unlimited

    double rate, baseline, noise, decay_ns, rise_ns, polarity, peak_amplitude, peak_fraction;

    std::mt19937 rng;

    std::chrono::steady_clock::time_point run_start;    ///< time of the first event, for pacing
};


/// Factory function used by polaris to create the module.
extern "C" SaberSimDAQ* create_SaberSimDAQ(plrsController* c);

/// Factory function used by polaris to destroy the module.
extern "C" void destroy_SaberSimDAQ(SaberSimDAQ* p);

#endif
