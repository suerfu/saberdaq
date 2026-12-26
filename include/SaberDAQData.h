// SaberDAQData: the data object passed between the saberdaq polaris modules.
//
// One object holds one event: the raw readout of every enabled V1720 board (one
// SaberBoardRawData per board), together with the board and trigger configuration and some
// run information (time stamp, event index, comment, ...). The DAQ module allocates a fixed
// set of these objects and they circulate through the module chain; their buffers are
// re-used for every event.
//
// An object without board data (IsHeader() true) is not an event: the DAQ sends one at the
// end of the run to mark its end.

#ifndef SABERDAQDATA_H
#define SABERDAQDATA_H 1

#include <ostream>
#include <vector>

#include "SaberBoardRawData.h"
#include "CAENV1495Parameter.h"
#include "CAENV1720Parameter.h"


/// One event (raw data of all boards) plus the configuration it was taken with.
class SaberDAQData {

public:

    /// Default constructor. Creates an object without board data, i.e. a header / end-of-run marker.
    SaberDAQData();

    /// Constructor from array of board parameters. Allocates one raw-data buffer per ADC
    /// board, large enough for one event as configured.
    SaberDAQData(std::vector<CAENV1720Parameter> adc, CAENV1495Parameter trigger);

    /// Copy constructor. Copies only the board data and the trigger parameter.
    SaberDAQData(const SaberDAQData& rhs);

    /// Destructor
    ~SaberDAQData() { ; };

    /// Assignment operator. Copies only the board data and the trigger parameter.
    SaberDAQData& operator=(const SaberDAQData& rhs);

    /// Function to add raw data of one more board.
    void AddBoardData(const SaberBoardRawData& b);

    CAENV1495Parameter GetTriggerParameter();

    /// Function to add/change trigger parameter.
    void AddTriggerParameter(const CAENV1495Parameter& a);

    vector<CAENV1720Parameter> GetADCParameters();

    /// Function to append the parameters of one more ADC board.
    void AddADCParameter(const CAENV1720Parameter& a);

    /// Function to write the raw board data directly to file (all boards, headers included).
    /// Declared to be virtual so that header object can write differently.
    virtual void Write(ostream& os);

    /// Returns number of boards recorded in this object.
    unsigned int size() { return board_data.size();}

    /// Element access operator. If argument exceeds vector length, will result in unpredictable behavior.
    SaberBoardRawData& operator[](unsigned int n);

    /// Returns a copy of the board data object. If argument exceeds vector length, will
    /// result in unpredictable behavior.
    SaberBoardRawData GetBoardData(int n);

    /// Returns a pointer to a board data object. If argument exceeds vector length, it will
    /// return 0 to indicate an error.
    SaberBoardRawData* GetBoardDataPtr(int n);

    /// Number of channels (summed over boards) whose waveform varies by more than min_dev
    /// ADC counts. See SaberBoardRawData::GetNSignal().
    int GetNSignal(int min_dev);

    string GetVersion() { return "1.0.0";}

    // Function to set and retrieve the entire configuration file
    //
    void SetConfig(string a) { config = a; }

    string GetConfig() { return config; }

    // Function to set and retrieve comment used in the run
    //
    void SetComment(string a) { comment = a; }

    string GetComment() { return comment; }

    // Function to set and retrieve the time stamp (Unix time in seconds, from the controller)
    //
    void SetTimeStamp(uint32_t a) { timestamp = a; }

    uint32_t GetTimeStamp() { return timestamp; }

    // Function to set and retrieve the period and source ("fpga" or "software") of the
    // periodic trigger
    //
    void SetRandomTriggerPeriod(uint32_t a) { random_trigger_period = a; }

    uint32_t GetRandomTriggerPeriod() { return random_trigger_period; }

    void SetRandomTriggerSource(string a) { random_trigger_src = a; }

    string GetRandomTriggerSource() { return random_trigger_src; }


    // Functions related to header information
    //

    /// True if the object holds no board data (end-of-run marker or SaberDAQHeader).
    bool IsHeader() { return (board_data.size() == 0); }

    // Sequential index of the event in the run, set by the DAQ module
    //
    void SetEventIndex(uint32_t a) { event_index = a; }

    uint32_t GetEventIndex() { return event_index; }

private:

    // board data stores actual waveform
    std::vector<SaberBoardRawData> board_data;

    // header information to store ADC and trigger configuration
    vector<CAENV1720Parameter> adc_parameters;

    CAENV1495Parameter trigger_parameter;

    // Information for global headers, run time, etc.

    string comment;

    string config;

    uint32_t timestamp;

    uint32_t random_trigger_period;

    uint32_t event_index;

    string random_trigger_src;

};

#endif
