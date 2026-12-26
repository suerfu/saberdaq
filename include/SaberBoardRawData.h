#ifndef SABERBOARDRAWDATA_H
    #define SABERBOARDRAWDATA_H 1

#include <vector>
#include <cstdint>

/// Per-event information that does not fit in the V1720 event header. Filled by CosmoZDAQ.
/// The vectors have one entry per enabled channel.
struct SaberBoardExtraData {
    bool valid = false;             //!< false: nothing below is set (V1720)
    uint64_t event_counter = 0;     //!< the header has only 24 bits
    bool time_valid = false;
    uint64_t time_tag = 0;          //!< full trigger time; the header has the lower 32 bits
    uint32_t channel_mask = 0;      //!< channels recorded in this event; others are filled with 0
    std::vector<uint32_t> valid_samples;
    bool pulse_info = false;        //!< pulse data computed by the board
    std::vector<uint32_t> pulse_height, pulse_area, pedestal, trigger_length;
};


class SaberBoardRawData {

public:

    // constructors and destructor

    SaberBoardRawData();

    ~SaberBoardRawData();

    SaberBoardRawData( const SaberBoardRawData& rhs);

    SaberBoardRawData& operator = ( const SaberBoardRawData& rhs);


    // related to raw memory

    unsigned int samp_per_chan();
        // number of samples per channel in an event

    unsigned int size();
        // number of data samples total allocated for storing waveform
        // headers excluded
    
    unsigned int size() const;

    unsigned int bytes();
        // number of data samples in bytes

    void AllocateBuffer( unsigned int n);

    uint32_t* GetBufferAddr();


    // access details of the event raw data

    bool Valid();

    int operator[]( int n);

    int operator[]( int n) const;

    unsigned int GetEventSize();

    unsigned int GetChannelMask();

    unsigned int GetNChannelEnabled();

    int GetBoardID();

    unsigned int GetEventID();

    uint32_t GetOptionField();
    
    uint32_t GetTimeTag();

    int GetNSignal( int dev);

    void SetADCBits( unsigned int bits){ sample_mask = (0x1<<bits)-1; }
        // resolution of the samples; 12 bits by default

    void SetExtraData( const SaberBoardExtraData& e){ extra = e; }

    const SaberBoardExtraData& GetExtraData() const { return extra; }

private:

    std::vector<uint32_t> buffer;

    int sample_mask = 0xfff;

    SaberBoardExtraData extra;

};

#endif
