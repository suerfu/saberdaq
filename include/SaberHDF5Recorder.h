// SaberHDF5Recorder: polaris recorder module that writes the events to an HDF5 file.
//
// Configure() opens the output file and uses the template event sent by the DAQ module
// to write the metadata (version, comment, configuration, time stamp, board and trigger
// parameters, and every configuration section outside [module] as a group of attributes).
// During the run each event is written as a uint16 dataset [channel][sample] named
// /adc_<board>/event_<n>, with the attributes index, counter, trigger_time_tag, option and
// timestamp; the buffer is then passed to next_module. The empty end-of-run event closes the
// file (timestamp_end and nb_events attributes).
//
// Output file name: command-line option "output", or <prefix>_YYYYMMDD_hhmmss.hdf5 with
// the command-line option "prefix" (default "Default").

#ifndef SABERH5RECORDER_H
#define SABERH5RECORDER_H 1

#include <string>
#include <sstream>

#include "plrsController.h"
#include "plrsModuleRecorder.h"

#include "SaberDAQData.h"

#include "H5FileManager.h"

/// Recorder module writing SaberDAQData events to an HDF5 file.
class SaberHDF5Recorder : public plrsModuleRecorder {

public:

    SaberHDF5Recorder(plrsController* c);

    ~SaberHDF5Recorder();

protected:

    /// Opens the output file and writes the metadata from the template event. Sets ERROR if
    /// the file cannot be created.
    void Configure();

    /// Writes the events still queued until the end-of-run event arrives, then closes the
    /// file. If the state becomes ERROR first, closes the file anyway.
    void Deconfigure();

    /// Resets the event counter.
    void PreRun();

    /// Writes events until the run ends or the end-of-run event arrives (which is put back
    /// in this module's own FIFO for Deconfigure()).
    virtual void Run();

    void PostRun();

private:

    // configuration function to set HDF5 attributes and directories
    //
    void ConfigureOutput(SaberDAQData*);

    // function to write actual event
    //
    void WriteToOutput(SaberDAQData*);

    // writes the closing attributes and closes the file; data is the end-of-run event, or 0
    // if the run ended without one (the current time is then used as timestamp_end)
    //
    void CloseOutput(SaberDAQData*);

    int next_addr;      ///< cached ID of the next module; -1 until GetNextModuleID() is called

    /// Output file name (see the top of this file).
    string GetFileName();

    /// Returns the ID of the module to send data to (next_module); loop-back to this module
    /// if missing or invalid. The result is cached.
    int GetNextModuleID();

    H5FileManager* h5man;

    //uint32_t timestamp_g;   // Global timestamp at the beginning of first dump.
    //uint32_t timestamp_l;   // Local timestamp of each dump.

    //set<string> parameter_added;
        // Used to keep track of added parameters.
        // In the end, all other parameters not added will be added as strings.

    unsigned int nb_adc_board;  ///< number of ADC boards, from the template event

    uint64_t evt_counter;       ///< number of events written in this run

    /*
    template< typename T>
    void AddAttribute(string  app_name, string attr_name, vector<T> attr, int rank=1, unsigned int dim[]={} ){
        h5man->AddAttribute<T>( app_name, attr_name, attr, rank, dim );
        parameter_added.insert(attr_name);
    }

    template< typename T>
    void AddAttribute(string  app_name, string attr_name, T attr ){
        h5man->AddAttribute<T>( app_name, attr_name, attr );
        parameter_added.insert(attr_name);
    }

    template< typename T>
    void AddAttribute( string full_name, T attr){
        h5man->AddAttribute<T>( GetDirectory(full_name), GetName(full_name), attr);
    }
    */

    /// Directory part of an HDF5 path: "/a/b/c" -> "/a/b", "c" -> "/".
    string GetDirectory(string foo) {
        if (foo[0] != '/')
            foo = "/" + foo;
        string sub = foo.substr(0, foo.find_last_of('/'));
        if (sub == "")
            sub = "/";
        return sub;
    }

    /// Name part of an HDF5 path: "/a/b/c" -> "c" (the whole string if it ends with '/').
    string GetName(string foo) {
        string sub = foo.substr(foo.find_last_of('/') + 1);
        if (sub == "")
            sub = foo;
        return sub;
    }

};


/// Factory function used by polaris to create the module.
extern "C" SaberHDF5Recorder* create_SaberHDF5Recorder(plrsController* c);

/// Factory function used by polaris to destroy the module.
extern "C" void destroy_SaberHDF5Recorder(SaberHDF5Recorder* p);


#endif
