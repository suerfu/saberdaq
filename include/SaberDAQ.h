// SaberDAQ: the polaris DAQ module that reads CAEN V1720 digitizers (and optionally triggers
// a CAEN V1495 FPGA board) over VME.
//
// Data flow: in Configure() the module allocates NBUFF SaberDAQData buffers sized from the
// board parameters. One of them is sent to the next module as the "template" event that the
// downstream modules use to configure themselves (e.g. the HDF5 file metadata); the others
// stay in this module's own FIFO. During the run each event is read into a free buffer and
// pushed to next_module; the last module of the chain sends the buffer back here. At the end
// of the run an empty SaberDAQData (IsHeader() true) is sent downstream to mark the end.
//
// Configuration: [module.daq.connectionN] (VME links), [module.daq.boardN] (V1720 boards),
// [module.daq.logic_trigger] (V1495) and [module.daq.periodic_trigger] (software or FPGA
// periodic trigger). Note that the "/module/daq/" prefix is hard-coded, so the module must
// be named "daq".

#ifndef SABERDAQ_H
#define SABERDAQ_H 1

#include <cstdint>  // needed for int32_t and uint32_t
#include <vector>
#include <map>
#include <chrono>

#include "ConfigParser.h"
#include "plrsModuleDAQ.h"
#include "plrsController.h"

#include "CAENV1495Parameter.h"
#include "CAENV1720Parameter.h"
#include "CAENV1720.h"
#include "CAENV1495.h"

#include "CAENVMElib.h"

/// One VME connection (link) as given in the configuration file.
typedef struct {
    string type;            ///< "vme_optical_link", "vme_usb", or "/direct<board dir>" (direct connection)
    int32_t link_number;    ///< link number passed to CAENVME_Init / CAENVME_Init2
    int32_t board_number;   ///< board number in a daisy chain
    int32_t handle;         ///< CAENVME handle; -1 while the connection is not established
} VMEConnection ;


/// DAQ module for CAEN V1720 digitizers and the V1495 trigger board.
///
/// State machine: Initialize() opens the VME connections, Configure() programs the boards
/// and allocates the data buffers, PreRun()/StartDAQ() arm the boards, Run() polls them
/// for events, PostRun() sends the end-of-run marker and stops the boards, and
/// Deconfigure()/Deinitialize() undo the configuration and close the connections.
class SaberDAQ : public plrsModuleDAQ {

public:

    /// Constructor. All necessary parameters can be retrieved through the polaris controller object.
    SaberDAQ(plrsController*);

    /// Destructor. Deletes the data buffers still queued in this module's FIFO.
    ~SaberDAQ();


protected:

    /// Reads the VME connection settings and opens all connections. Sets ERROR on failure.
    void Initialize();

    /// Programs the trigger and digitizer boards, then allocates the NBUFF data buffers and
    /// sends the template event to the next module.
    void Configure();

    /// Stops the boards if needed and forgets the board objects and parameters.
    void Deconfigure();

    /// Stops the boards if needed and closes all VME connections.
    void Deinitialize();

    /// Starts the V1495 and V1720 boards; if a board waits for the first trigger to start
    /// (FIRST_TRIG_CON), sends that trigger from the V1495.
    void StartDAQ();

    /// Stops all boards.
    void StopDAQ();

    /// Starts the boards (calls StartDAQ()).
    void PreRun();

    /// Event loop: PreEvent(), Event(), PostEvent() until the state leaves RUN.
    void Run();

    /// Issues the periodic (software or FPGA) trigger when it is due.
    void PreEvent();

    /// Reads one event from every board into a free buffer and passes it on, if all boards
    /// have an event ready.
    void Event();

    /// Requests the end of the run (command "max-evt") when the event limit is reached.
    void PostEvent();

    /// Sends the end-of-run marker downstream and stops the boards.
    void PostRun();

    vector<CAENV1495Parameter> GetTriggerParameter() { return param_trig;}

    vector<CAENV1720Parameter> GetADCParameter() { return param_adc;}

    /// Returns the ID of the module to send data to (config key next_module). Falls back to
    /// this module itself (loop-back) if it is missing or invalid. The result is cached.
    int GetNextModuleID();

private:

    int next_addr;      ///< cached ID of the next module; -1 until GetNextModuleID() is called

    /// Store the status of communication with VME.
    CVErrorCodes error_code;

    /// Store all handles created. Used in freeing memory.
    vector<int32_t> handles;

    /// Map for all VME connection types and parameters specified in the config file.
    /// The string key is the connection's config directory (e.g. "/module/daq/connection0/"),
    /// or the board's directory (e.g. "/module/daq/board0/") for a board with connect_via = "direct";
    /// the VMEConnection struct contains the connection type, link number and board number.
    std::map< string, VMEConnection > vme_connection;


    // ********** Board Parameters **********

    /// Vector for storing FPGA trigger parameters. Always holds one entry after Configure()
    /// (default parameters if the trigger board is disabled).
    vector<CAENV1495Parameter> param_trig;

    /// Vector for storing ADC parameters (enabled boards with at least one channel).
    vector<CAENV1720Parameter> param_adc;

    // ********** Actual VME Board Objects **********

    /// FPGA trigger instances. Typically there will be only one.
    vector<CAENV1495> v1495;

    /// Digitizer objects. Can be multiple; same order as param_adc.
    vector<CAENV1720> v1720;

    static const int NBUFF = 64;    ///< number of data buffers circulating between the modules

    /// Flag for enabling/disabling random sampling/trigger.
    bool rand_trig;

    /// Period of the random (periodic) trigger in milliseconds.
    float rand_trig_period_ms;

    /// If true, random trigger will be issued from V1495 board.
    bool rand_trig_via_fpga;

    /// Start of board is via external trigger signal.
    bool ext_trig_to_start;

    /// Used in auto trigger mode. Returns true if it is time to re-trigger, i.e. more than
    /// rand_trig_period_ms has passed since the last trigger (and then restarts the timer).
    bool UpdateTimeSinceLastTrigger();

    /// Count total number of events.
    unsigned int event_counter;

    /// Total number of events to accumulate (command-line option "event" or "e"; default 0xffffffff).
    unsigned int total_event_number;

    /// Time of the last periodic trigger.
    std::chrono::time_point<std::chrono::steady_clock> trig_time_prev;

    /// Scratch: current time.
    std::chrono::time_point<std::chrono::steady_clock> trig_time_cur;
};


/// Factory function used by polaris to create the module.
extern "C" SaberDAQ* create_SaberDAQ(plrsController* c);

/// Factory function used by polaris to destroy the module.
extern "C" void destroy_SaberDAQ(SaberDAQ* p);

#endif
