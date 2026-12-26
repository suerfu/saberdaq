#ifndef COSMOZPROTOCOL_H
    #define COSMOZPROTOCOL_H 1

/// Wire protocol between saberdaq (CosmoZAgentDevice) and cosmoz/cszagent.cpp.
///
/// This header is also compiled on the Cosmo-Z itself: keep it C++11 and free of dependencies.
///
/// host -> agent : text commands, one per line ("capture 0xf 1000 normal 1\n")
/// agent -> host : frames: CszFrameHeader followed by `length` bytes of payload
///
/// Every command is answered by zero or more CSZ_FRAME_EVENT frames and then exactly one
/// CSZ_FRAME_OK or CSZ_FRAME_ERROR frame with a text payload. On connection the agent sends one
/// CSZ_FRAME_OK frame starting with "cszagent <protocol version>".
/// Integers are little-endian (both the Zynq ARM and x86 are).

#include <stdint.h>

static const int      CSZ_PROTOCOL_VERSION = 1;
static const int      CSZ_AGENT_PORT = 1070;        // 1069 is used by the vendor's cszserver
static const uint32_t CSZ_FRAME_MAGIC = 0x465a5343; // "CSZF"
static const uint32_t CSZ_MAX_PAYLOAD = 512u<<20;   // capture memory of the board

enum CszFrameType {
    CSZ_FRAME_OK    = 1,
    CSZ_FRAME_ERROR = 2,
    CSZ_FRAME_EVENT = 3     // CszEventHeader + uint16 samples[channel][sample]
};

struct CszFrameHeader {
    uint32_t magic;
    uint32_t type;
    uint32_t length;
};

enum CszEventFlags {
    CSZ_EVENT_TIME_VALID = 1,   // time48 is the time of this event
    CSZ_EVENT_PULSE_INFO = 2    // height ... trigger_length are valid (event mode)
};

struct CszEventHeader {
    uint64_t time48;            // 10 ns units since the FPGA was started
    uint32_t chmask;            // bit 0 = CH1; samples follow for each bit set, lowest first
    uint32_t nsamples;          // per channel
    uint32_t flags;
    uint32_t height;            // pulse height above/below pedestal
    uint32_t area;              // sum over the trigger period
    uint32_t pedestal;
    uint32_t trigger_length;
    uint32_t reserved;
};

static_assert( sizeof( CszFrameHeader )==12, "unexpected padding in CszFrameHeader" );
static_assert( sizeof( CszEventHeader )==40, "unexpected padding in CszEventHeader" );

#endif
