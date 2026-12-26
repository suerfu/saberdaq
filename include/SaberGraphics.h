// SaberGraphics: polaris module that streams events over TCP to the Python live monitor
// and event viewer. See the class documentation below for configuration and wire format.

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
///
/// Threading: everything runs in the module's own thread; the sockets are non-blocking, so
/// a slow or stuck client never holds up the data flow (it just skips events).
class SaberGraphics : public plrsStateMachine {

public:

    SaberGraphics(plrsController* c);

    /// Closes the server and all client connections.
    ~SaberGraphics();

protected:

    /// Reads the settings, opens the TCP server and passes on the template event.
    void Configure();

    /// Passes on the remaining events and closes the server.
    void Deconfigure();

    /// Called repeatedly during the run: accepts new clients, publishes and passes on one
    /// event, and sends pending bytes to the clients.
    void Run();

    /// Handles the commands "pause" and "go".
    void CommandHandler();

private:

    /// One connected viewer.
    struct Client {
        int fd;
        std::string out;    // bytes waiting to be sent
        size_t sent;        // bytes of out already sent
    };

    /// Returns the ID of the module to send data to (next_module, or next); loop-back to this
    /// module if missing or invalid. The result is cached.
    int GetNextModuleID();

    /// Opens the non-blocking listening socket. Returns false (after printing why) on failure.
    bool OpenServer();

    /// Closes the listening socket and all client connections.
    void CloseServer();

    /// Accepts all pending connections.
    void AcceptClients();

    /// Sends as much pending data to each client as the socket accepts; drops broken clients.
    void FlushClients();

    /// Queues the event for every idle client, unless paused, nobody is idle, or the last
    /// event was sent less than update_interval ago.
    void Publish(SaberDAQData* data);

    /// Encodes the event in the wire format described above.
    std::string Encode(SaberDAQData* data);

    int next_addr;      ///< cached ID of the next module; -1 if not yet determined

    int listen_fd;      ///< listening socket; -1 if not open

    std::vector<Client> clients;

    int port;

    std::string bind_addr;

    double update_interval;     // seconds

    bool paused;

    std::chrono::steady_clock::time_point last_publish;

    unsigned long nb_published;
};


/// Factory function used by polaris to create the module.
extern "C" SaberGraphics* create_SaberGraphics(plrsController* c);

/// Factory function used by polaris to destroy the module.
extern "C" void destroy_SaberGraphics(SaberGraphics* p);


#endif
