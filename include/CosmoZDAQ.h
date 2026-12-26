#ifndef COSMOZDAQ_H
    #define COSMOZDAQ_H 1

#include "plrsStateMachine.h"

#include "CosmoZDevice.h"
#include "CosmoZParameter.h"
#include "SaberDAQData.h"

#include <chrono>
#include <deque>
#include <memory>


/// CosmoZDAQ reads triggered waveforms from a Cosmo-Z Mini digitizer (4 channels, 14 bit,
/// 125 MS/s, https://www.cosmoz.jp/cszmini.html).
///
/// It takes the place of SaberDAQ in the module chain and produces the same SaberDAQData, so that
/// SaberHDF5Recorder and SaberGraphics are used unchanged. One module reads one board, configured
/// in [module.<name>.board0]; cfg/cosmoz_mini.toml describes all settings.
class CosmoZDAQ : public plrsStateMachine {

public:

    CosmoZDAQ( plrsController* c );

    ~CosmoZDAQ();

protected:

    void Initialize();      // connects

    void Configure();

    void Deconfigure();

    void Deinitialize();

    void PreRun();

    void Run();

    void PostRun();

private:

    static const int NBUFF = 256;

    int GetNextModuleID();

    void Fail( const std::string& what );

    void FreeBuffers();

    void Queue( std::vector<CosmoZWaveform>& batch );
        //!< Converts a batch to events; in event mode merges coincident channels.

    bool SendOne();
        //!< Sends the oldest queued event if a buffer is free.

    void Fill( SaberDAQData* data, const std::vector<CosmoZWaveform>& ev );

    int next_addr;

    CosmoZParameter param;

    std::unique_ptr<CosmoZDevice> device;

    std::deque< std::vector<CosmoZWaveform> > pending;
        //!< each entry holds the waveforms of one event

    bool length_reported = false;

    uint64_t event_counter;

    uint64_t total_event_number;    // 0: unlimited

    std::chrono::steady_clock::time_point last_auto, last_monitor;
};


extern "C" CosmoZDAQ* create_CosmoZDAQ( plrsController* c );

extern "C" void destroy_CosmoZDAQ( CosmoZDAQ* p );

#endif
