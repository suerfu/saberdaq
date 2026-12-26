// SaberBoardRawData: the raw readout of one CAEN V1720 board for one event.
//
// The buffer holds exactly what the board sends: a 4-word (32-bit) event header followed by
// the samples, channel after channel, two 12-bit samples per 32-bit word (the earlier
// sample in the low 16 bits). Header words:
//   word 0: bits 28-31 = 0xa, bits 0-27 = event size in 32-bit words
//   word 1: bits 0-7 = channel mask, bits 8-23 = pattern (option field), bits 27-31 = board ID
//   word 2: bits 0-23 = event counter
//   word 3: trigger time tag
// The buffer is allocated once (AllocateBuffer) and re-used for every event.

#ifndef SABERBOARDRAWDATA_H
#define SABERBOARDRAWDATA_H 1

#include <vector>
#include <cstdint>

/// Raw V1720 event data of one board (header words plus packed samples).
class SaberBoardRawData {

public:

    // constructors and destructor

    SaberBoardRawData();

    ~SaberBoardRawData();

    SaberBoardRawData(const SaberBoardRawData& rhs);

    SaberBoardRawData& operator = (const SaberBoardRawData& rhs);


    // related to raw memory

    /// Number of samples per channel in an event.
    unsigned int samp_per_chan();

    /// Number of data samples allocated for storing waveforms (all channels), headers excluded.
    unsigned int size();

    unsigned int size() const;

    /// Size of the whole buffer (headers included) in bytes.
    unsigned int bytes();

    /// Grows the buffer to n bytes (n/4 words), filling with zeros. Never shrinks it.
    void AllocateBuffer(unsigned int n);

    /// Address of the buffer, e.g. to read a board's FIFO into it.
    uint32_t* GetBufferAddr();


    // access details of the event raw data

    /// Checks the event header: begin-of-event marker 0xa and the event size.
    bool Valid();

    /// Sample n counted over all channels (channel-major), or -1 if n is beyond the buffer.
    int operator[](int n);

    int operator[](int n) const;

    unsigned int GetEventSize();

    unsigned int GetChannelMask();

    unsigned int GetNChannelEnabled();

    int GetBoardID();

    unsigned int GetEventID();

    uint32_t GetOptionField();

    uint32_t GetTimeTag();

    /// Number of enabled channels whose waveform varies (max - min) by more than dev ADC counts.
    int GetNSignal(int dev);

private:

    std::vector<uint32_t> buffer;   ///< raw 32-bit words: 4 header words, then the samples

};

#endif
