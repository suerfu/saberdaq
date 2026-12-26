// SaberDecoder: reader for SABRE raw binary data files (the format written by the former raw
// recorder), with conversion to HDF5.
//
// File layout (32-bit little-endian words):
//   0xcc1234cc ...   serialized ConfigParser (configuration of the run)
//   0xaa1234aa size version begin_time   global header, followed by
//       0xae1234ae ...   serialized V1495 (trigger) parameters, and/or
//       0xad1234ad ...   serialized V1720 (ADC) parameters, one block per board
//   0xaa1234aa size ...   closing of the global header
//   0xee1234ee size ...   event header
//   events: for each event, the raw V1720 readout of every board in turn (see SaberBoardRawData)
//   0xee1234ee size       closing of the event block (8 bytes)
//   0xff1234ff size version end_time 0xff1234ff   closing global header
// Header sizes are in bytes and include the marker and size words.

#ifndef SABERDECODER_H
#define SABERDECODER_H 1


#include "CAENV1495Parameter.h"
#include "CAENV1720Parameter.h"

#include "ConfigParser.h"

#include "SaberRawWaveform.h"

#include "H5FileManager.h"

#include <fstream>
#include <vector>

using namespace std;


/// Decoder class used to read SABRE raw data file and retrieve waveforms.
///
/// Usage: call Decode() with an open file stream, then GetEvent() for random access to
/// individual events, or WriteHDF5() to convert the whole file.
class SaberDecoder {

public:

    /// Constructor.
    SaberDecoder() {
        input = 0;
        begin_time = end_time = 0;
        bytes_total = 0;
        bytes_header_end = bytes_header_beg = 0;
        bytes_per_event = 0;
    }

    /// Destructor. The input stream is not owned and not closed.
    ~SaberDecoder() {;}


    /// Decodes the file headers of the given stream and prepares random access to the events.
    /// Returns 0 on success, -1 on error.
    int Decode(ifstream*);

    /// This function will write the contents of SABRE raw file into an HDF5 file managed by the manager.
    /// The H5FileManager must have opened an HDF5 file.
    /// Input argument is a pointer to HDF5 file manager.
    void WriteHDF5(H5FileManager* man);

    /// Return the starting time of the run.
    uint32_t GetBeginTime() { return begin_time;}

    /// Return the ending time of the run (0 if the file was not properly closed).
    uint32_t GetEndTime() { return end_time;}

    /// Return the config parser object used in the run.
    ConfigParser GetConfigParser() { return config;}

    /// Get total number of events in the raw file.
    /// Event number is calculated from size of file minus header size, divided by size of each event.
    uint64_t GetEventNumber() {
        if (bytes_per_event > 0)
            return (bytes_total - bytes_header_beg - bytes_header_end) / bytes_per_event;
        else
            return 0;
    }


    /// Get trigger settings used in the run.
    /// For details, refer to V1495 parameter class.
    vector<CAENV1495Parameter> GetTrigParameter();


    /// Get ADC settings used in the run.
    /// For details, refer to V1720 parameter class.
    vector<CAENV1720Parameter> GetADCParameter();


    /// Read input from stream, and decode event according to the given ADC parameters in the header.
    /// Function returns SaberRawWaveform objects that contain waveform, threshold, sampling frequency,
    /// channel descriptor, etc.
    /// Each entry in the vector corresponds to the waveform of one enabled channel (all boards,
    /// in order). An empty vector is returned on error.
    vector<SaberRawWaveform> GetEvent(uint64_t index);


private:

    /// Begin time of the run.
    uint32_t begin_time;

    /// End time of the run.
    uint32_t end_time;

    /// Total number of bytes for the entire file.
    /// Since there could be overflow, uint64 is used instead of 32.
    uint64_t bytes_total;

    /// Total number of bytes per event.
    uint32_t bytes_per_event;

    /// Number of bytes in the global header.
    /// Used in skipping correct number of bytes in random access of event.
    uint32_t bytes_header_beg;

    /// Number of bytes in the global ending header.
    uint32_t bytes_header_end;

    /// Input stream.
    /// Every time this is set, parameters will refresh.
    ifstream* input;

    /// Configuration parser
    ConfigParser config;

    /// Trigger parameters
    vector<CAENV1495Parameter> param_trig;

    /// ADC parameters
    vector<CAENV1720Parameter> param_adc;

    /// Used to set and specify raw file.
    /// In case of corrupted input stream, negative values are returned.
    int SetInputStream(ifstream*);

    /// Calling this function will start decoding the header.
    /// Returns 0 on success, 1 if the closing header is missing, -1 or -2 (unsupported version) on error.
    int DecodeHeader();


    /// Get the next word without extracting.
    uint32_t Probe(ifstream&);

    /// Probe next n words.
    /// Returned as a vector.
    vector<uint32_t> Probe(ifstream&, int n);

    /// Extract next word for reading.
    uint32_t Read(ifstream&);

};

#endif
