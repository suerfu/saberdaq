#ifndef SABERGRAPHICS_H
    #define SABERGRAPHICS_H 1

#include "plrsStateMachine.h"
#include "SaberDAQData.h"

#include <chrono>
#include <string>
#include <vector>


/// SaberGraphics streams events to the Python real-time monitor and event viewer.
///
/// The module sits in the data pipeline like before (data are passed to next_module
/// unchanged), but instead of drawing with ROOT it serves the most recent event over TCP
/// to any number of clients (python/saberdaq-monitor.py, python/saberdaq-viewer.py --live).
///
/// Configuration ([module.graphics] in the TOML file):
///   port            = 6510          TCP port to listen on
///   bind            = "127.0.0.1"   address to listen on; "0.0.0.0" allows remote viewers
///   update_interval = 0.2           minimum seconds between events sent (0 = as fast as clients read)
///   next_module     = "daq"         where to pass the data
/// (refresh_rate, the update interval in seconds of the old ROOT module, is still accepted.)
///
/// Commands: /graphics/pause stops streaming, /graphics/go resumes.
///
/// Wire format of one event (all integers little-endian):
///   "SBEV" | uint32 header length | JSON header | samples
/// The JSON header describes the boards in order; for each board the samples follow as a
/// uint16 matrix [channel][sample] for the enabled channels (12-bit ADC values, as stored
/// in the HDF5 files). See python/saberview/stream.py.

class SaberGraphics : public plrsStateMachine {

public:

    SaberGraphics( plrsController* c);

    ~SaberGraphics();

protected:

    void Configure();

    void Deconfigure();

    void Run();

    void CommandHandler();

private:

    struct Client {
        int fd;
        std::string out;    // bytes waiting to be sent
        size_t sent;        // bytes of out already sent
    };

    int GetNextModuleID();

    bool OpenServer();

    void CloseServer();

    void AcceptClients();

    void FlushClients();

    void Publish( SaberDAQData* data );

    std::string Encode( SaberDAQData* data );

    int next_addr;

    int listen_fd;

    std::vector<Client> clients;

    int port;

    std::string bind_addr;

    double update_interval;     // seconds

    bool paused;

    std::chrono::steady_clock::time_point last_publish;

    unsigned long nb_published;
};



extern "C" SaberGraphics* create_SaberGraphics( plrsController* c);


extern "C" void destroy_SaberGraphics( SaberGraphics* p);


#endif
