// SaberRawWaveform: the waveform of one channel in one event, as read from a raw data file
// by SaberDecoder ("raw" in that the original digitizer counts are stored), together with
// the channel's settings and the event's header information.

#ifndef SABERRAWWAVEFORM_H
#define SABERRAWWAVEFORM_H 1

#include "Waveform.h"

#include <vector>
#include <algorithm>
#include <string>
#include <stdint.h>

using std::vector;
using std::string;


/// This class contains information that is available in the raw data file. It does not contain
/// processed information such as pulse height or integral.
class SaberRawWaveform : public Waveform<uint16_t> {

public:

    /// Default constructor
    SaberRawWaveform();

    /// Copy constructor. Copies everything except the option field.
    SaberRawWaveform(const SaberRawWaveform& rhs);

    /// Destructor
    ~SaberRawWaveform();

    /// Assignment operator. Copies the channel and event information, but not the samples
    /// or the option field.
    SaberRawWaveform& operator=(const SaberRawWaveform& rhs);


    /// Get event ID. This is the event ID (event counter) obtained from board.
    uint64_t GetEventID();
    /// Set event ID.
    void SetEventID(uint64_t s);


    /// Get board ID
    int GetBoardID();
    /// Set board ID
    void SetBoardID(int s);


    /// Get channel ID
    int GetChannelID();
    /// Set channel ID
    void SetChannelID(int s);


    /// Get descriptor
    int GetDescriptor();
    /// Set descriptor
    void SetDescriptor(int s);


    /// Get label. Label is a string that can be used to identify waveform.
    string GetLabel();
    /// Set label.
    void SetLabel(string s);


    /// Get trigger time tag.
    uint32_t GetTrigTimeTag();
    /// Set trigger time tag.
    void SetTrigTimeTag(uint32_t s);

    /// Set / get the option (pattern) field of the board's event header.
    void SetOptionField(uint32_t a);
    uint32_t GetOptionField() { return option; };

    /// Get / set the channel's trigger threshold (ADC counts).
    int GetThreshold();
    int GetThreshold() const;
    void SetThreshold(int s);

    /// Get time cross threshold.
    int GetTXThreshold();
    /// Set time cross threshold.
    void SetTXThreshold(int s);

    /// Returns a vector of sample indices where the waveform crosses a set level: going up
    /// through it if pos_polarity, otherwise going down. Each index is that of the first
    /// sample at or beyond the level.
    vector<int> GetTXThreshold(int level, bool pos_polarity = false);

    /// Get DAC offset
    int GetDAC();
    /// Set DAC offset
    void SetDAC(int s);


    /// Get / set the number of samples before the trigger.
    int GetPreTrigSample();
    void SetPreTrigSample(int s);

    /// Get / set the number of samples after the trigger.
    int GetPostTrigSample();
    void SetPostTrigSample(int s);

    /// Get / set the time between two samples in ns.
    int GetSampleInterval();
    void SetSampleInterval(int s);

    int GetMax() { return *std::max_element(cbegin(), cend());}

    int GetMin() { return *std::min_element(cbegin(), cend());}

    /// Maximum of samples [i, j).
    int GetMax(int i, int j) { return *std::max_element(cbegin() + i, cbegin() + j);}

    /// Minimum of samples [i, j).
    int GetMin(int i, int j) { return *std::min_element(cbegin() + i, cbegin() + j);}

    /// Index of the maximum sample.
    int GetMaxIndex() { return std::max_element(cbegin(), cend()) - cbegin(); }

    /// Index of the minimum sample.
    int GetMinIndex() { return std::max_element(cbegin(), cend()) - cbegin(); }

private:

    uint64_t event_id;

    int board_id;

    int channel_id;

    int sample_interval;    ///< time between two samples in ns.

    uint32_t trig_time_tag;

    int threshold;

    int txthreshold;

    int dac;

    int option;

    int descriptor;

    string label;

    int pre_trig_sample;

    int post_trig_sample;
};


#endif
