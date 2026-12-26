// TestDAQ: an older test DAQ module that fills events with synthetic pulse shapes without
// accessing any hardware (no VME connection is opened).
//
// It reads the same configuration as SaberDAQ and sends the headers of the old raw-file
// format (SaberDAQHeader objects: global header 0xaa1234aa with the serialized board
// parameters, event header 0xee1234ee, closing header 0xff1234ff) to the next module.
// For a hardware-free DAQ that matches the current recorders, see SaberSimDAQ.

#ifndef TESTDAQ_H
#define TESTDAQ_H 1

#include <cstdint>  // needed for int32_t and uint32_t
#include <vector>
#include <map>
#include <chrono>

#include <cmath>

#include "ConfigParser.h"
#include "plrsModuleDAQ.h"
#include "plrsController.h"

#include "SaberDAQ.h"

#include "CAENV1495Parameter.h"
#include "CAENV1720Parameter.h"


/// Test pulse shape: returns the ADC value at time x (us) for an acquisition window of
/// length range (us).
typedef int (*TestFunction)(float x, float range);

/// Baseline at 3969 with a fast linear drop of 400 counts at range/5 and an exponential recovery.
int TriPulse(float x, float range);

/// Rectangular pulse of 95 counts between 2/5 and 3/5 of the window.
int RecPulse(float x, float range);

/// Baseline at 3965 with random 50-count dips (about 2% of the samples); x and range are unused.
int Gauss(float x, float range);

/// TriPulse with random 50-count dips (about 1% of the samples).
int Scint(float x, float range);



/// Test DAQ module producing synthetic events in the old raw-file format.
class TestDAQ : public plrsModuleDAQ {

public:

    /// Constructor. All necessary parameters can be retrieved through polaris controller object.
    TestDAQ(plrsController*);

    /// Destructor. Deletes the buffers still queued in this module's FIFO.
    ~TestDAQ();

protected:

    /// Checks the connection settings (as SaberDAQ does) but opens no connection.
    void Initialize();

    /// Reads the board parameters, allocates the data buffers and sends the global header.
    void Configure();

    /// Note: polaris calls Deconfigure(), not this function.
    void UnConfigure();

    /// Note: polaris calls Deinitialize(), not this function.
    void CleanUp();

    void StartDAQ();

    void StopDAQ();

    /// Sends the event header and starts the (simulated) DAQ.
    void PreRun();

    void PreEvent();

    /// Fills one free buffer with synthetic waveforms and passes it on.
    void Event();

    /// Requests the end of the run (command "max-evt") when the event limit is reached.
    void PostEvent();

    /// Sends the closing event header and the closing global header.
    void PostRun();

    vector<CAENV1495Parameter> GetTriggerParameter() { return param_trig;}

    vector<CAENV1720Parameter> GetADCParameter() { return param_adc;}

private:

    std::map< string, VMEConnection > vme_connection;

    vector<CAENV1495Parameter> param_trig;

    vector<CAENV1720Parameter> param_adc;

    static const int NBUFF = 64;

    bool rand_trig;

    float rand_trig_period;

    bool rand_trig_via_fpga;

    bool ext_trig_to_start;

    /// Returns true if more than rand_trig_period (compared in microseconds) has passed since
    /// the last trigger, and then restarts the timer. Not used by the event loop.
    bool UpdateTimeSinceLastTrigger();

    unsigned int event_counter;

    unsigned int total_event_number;

    std::chrono::time_point<std::chrono::steady_clock> trig_time_prev;

    std::chrono::time_point<std::chrono::steady_clock> trig_time_cur;

    /// Fills `bytes` (a board buffer of bytes_to_read bytes) with a V1720-like event: the
    /// event size and channel mask header words, then the samples of each enabled channel
    /// computed with ftest[channel]. Header words 2 and 3 are left unchanged.
    void ReadFIFO(CAENV1720Parameter, uint32_t* bytes, uint32_t bytes_to_read);

    TestFunction ftest[8];      ///< pulse shape used for each channel
};


/// Factory function used by polaris to create the module.
extern "C" TestDAQ* create_TestDAQ(plrsController* c);

/// Factory function used by polaris to destroy the module.
extern "C" void destroy_TestDAQ(TestDAQ* p);

#endif
