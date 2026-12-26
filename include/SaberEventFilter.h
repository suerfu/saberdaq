// SaberEventFilter: polaris module that passes on only events with signals.
//
// Events (SaberDAQData) with at least `nsig` channels whose waveform varies by more than
// `min_dev` ADC counts are sent to next_module; the others are returned to prev_module
// (normally the DAQ, so that the buffer is re-used). Headers always pass.
//
// Configuration ([module.<name>]): next_module, prev_module, nsig (default 0),
// min_dev (default 7). Command-line option fevent: stop the run (command "max-evt") after
// this many events have passed the filter.

#ifndef SaberEventFilter_H
#define SaberEventFilter_H 1

#include <string>

#include "plrsController.h"
#include "plrsModuleRecorder.h"

#include "SaberDAQData.h"

/// Module that forwards events with enough signal channels and rejects the others.
class SaberEventFilter : public plrsStateMachine {

public:

    SaberEventFilter(plrsController* c);

    ~SaberEventFilter();

    /// Returns true if the event is to be passed on: headers always, events if
    /// GetNSignal(min_dev) >= nsig. Counts the events that pass.
    bool Pass(SaberDAQData* d);

    string GetModuleName() { return "filter";}

protected:

    /// Reads the next/previous module and the filter settings.
    void Configure();

    /// Forwards or rejects the events still queued.
    void Deconfigure();

    /// Resets the counter of passed events.
    void PreRun();

    /// Filters events until the run ends.
    virtual void Run();

    /// Keeps filtering until the end-of-run object (empty SaberDAQData, or TestDAQ's closing
    /// header 0xff1234ff) has gone through.
    void PostRun();

//    void CleanUp(){;}

    int addr_prev;  ///< module to return rejected events to

    int min_dev;    ///< minimum max-min variation (ADC counts) for a channel to count as a signal

    int nsig;       ///< minimum number of signal channels for an event to pass

private:

    unsigned int evt_counter;   ///< number of events passed in this run

    unsigned int max_event;     ///< stop the run after this many passed events
};


/// Factory function used by polaris to create the module.
extern "C" SaberEventFilter* create_SaberEventFilter(plrsController* c);

/// Factory function used by polaris to destroy the module.
extern "C" void destroy_SaberEventFilter(SaberEventFilter* p);


#endif
