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
///   rise_ns        = 15        rise time constant
///   polarity       = -1        -1: negative pulses (PMT anode), +1: positive
///   peak_amplitude = 600       amplitude of the photo-peak line (ADC counts)
///   peak_fraction  = 0.3       fraction of events in the photo peak, the rest is a falling continuum
///   seed           = 0         random seed (0: different every run)
/// The first enabled channel of each board gets the pulse; other enabled channels get 10%
/// cross-talk of it.

class SaberSimDAQ : public plrsStateMachine {

public:

    SaberSimDAQ( plrsController* c);

    ~SaberSimDAQ();

protected:

    void Configure();

    void Deconfigure();

    void Run();

    void PostRun();

private:

    plrsBackoff no_buffer;  //!< waits a little longer each time no free buffer is available

    int GetNextModuleID();

    void FreeBuffers();

    void Fill( SaberDAQData* data );

    static const int NBUFF = 64;

    int next_addr;

    std::vector<CAENV1720Parameter> param_adc;

    uint64_t event_counter;

    uint64_t total_event_number;

    double rate, baseline, noise, decay_ns, rise_ns, polarity, peak_amplitude, peak_fraction;

    std::mt19937 rng;

    std::chrono::steady_clock::time_point run_start;
};


extern "C" SaberSimDAQ* create_SaberSimDAQ( plrsController* c);

extern "C" void destroy_SaberSimDAQ( SaberSimDAQ* p);

#endif
