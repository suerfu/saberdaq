/// \file CAENV1720Parameter.h
/// Declares the parameter classes of the CAEN V1720 digitizer:
/// CAENV1720ChannelParameter (settings of one input channel) and CAENV1720Parameter (all settings
/// of one board, including the 8 channels).
///
/// CAENV1720Parameter is filled from the configuration file (SetParamFromConfig), used by
/// CAENV1720 to program the board, provides the event-size arithmetic used by the readout, and
/// can write itself into a binary header (Serialize/Deserialize) or into HDF5 attributes (ExportHDF5).

#ifndef CAENV1720PARAMETER_H
    #define CAENV1720PARAMETER_H

#include "VMEBoardParameter.h"
#include "ConfigParser.h"
#include "CAENV1720Registers.h"

#include <cstdint>
#include <string>

#include "H5FileManager.h"

/// Settings of one input channel of a V1720 board.
/// A plain data holder; the board-level masks (enable, local trigger, ...) are in CAENV1720Parameter.
class CAENV1720ChannelParameter {

public:

    //CAENV1720ChannelParameter();

    //~CAENV1720ChannelParameter();

    //CAENV1720ChannelParameter& operator= (const CAENV1720ChannelParameter& rhs);

    /// Index of the board the channel belongs to (not set by CAENV1720Parameter).
    unsigned int board_id;

    /// Channel number on the board (not set by CAENV1720Parameter).
    unsigned int channel_id;

    // ---- local channel setting ----

    /// Local channel threshold (12-bit ADC counts).
    uint32_t threshold;

    /// # of sample that signal must stay above/below threshold to issue a local trigger.
    uint32_t tcrossthresh;

    /// DAC register controls DC offset applied to the signal (16-bit).
    uint32_t dac;

    /// Custom pattern to describe characteristics of channels.
    uint32_t descriptor;

    /// A string for each channel that labels what the channel is. Typically illustrates the type of input.
    string label;

    /// Used to uniquely identify a channel.
    string name;

    /// Number of pre-trigger samples in the channel's data.
    int pre_trig_sample;

    /// Number of post-trigger samples in the channel's data.
    int post_trig_sample;
};

/// Parameters of CAEN V1720 digitizer.
///
/// The public data members are the settings that CAENV1720 writes to the board registers.
class CAENV1720Parameter : public VMEBoardParameter {

public:

    /// Constructor. Sets default values (base address 0x32110000, no channel enabled,
    /// no trigger source enabled, 1024 pre- and post-trigger samples, ...).
    CAENV1720Parameter();

    /// Destructor.
    ~CAENV1720Parameter();

    /// Reads the parameters of the board from the configuration parser.
    /// This method will be used to initialize the parameter object for the board from the
    /// user-specified config file.
    ///
    /// s is the directory of this board in the configuration, ending with "/". Every setting is
    /// first taken from the wildcard directories (/module/daq/board*/ and channel*/) and then
    /// overridden by the board- and channel-specific entries. If neither s nor the wildcard board
    /// directory exist, the defaults are kept.
    void SetParamFromConfig(ConfigParser*, string s = "/module/daq/board0/");

    /// Version of the binary header written by Serialize (3: with coin_level and coin_window).
    uint32_t GetVersion() {
        return 3;
    }

    /// The model of the ADC board used.
    uint32_t GetModel() {
        return 1720;
    }

    /// Return a string summarizing all parameters.
    string GetPrintString();

    /// Total number of physical channels on the board
    static const int NCHANNEL = 8;

    /// Fixed-length array that holds the actual data
    CAENV1720ChannelParameter channel_param[ NCHANNEL ];

    /// CAENV1720 has fixed 8 channels.
    unsigned int GetNChannel() { return NCHANNEL; }

    /// Returns a vector containing list of enabled channels (copies, in channel order).
    vector< CAENV1720ChannelParameter > GetEnabledChannels() {
        vector< CAENV1720ChannelParameter > result;
        for (unsigned int i = 0; i < NCHANNEL; i++) {
            if (ChannelNEnabled(i)) {
                result.push_back(channel_param[i]);
            }
        }
        return result;
    }

    /// Returns number of enabled channels.
    unsigned int GetNChannelEnabled();

    /// Checks if channel i is enabled.
    bool ChannelNEnabled(int i) {
        return ((ch_enable_mask & (0x1<<i)) != 0);
    }

    // ---- event size ----
    // In the V1720 readout two 12-bit samples are packed into one 32-bit word, and every event
    // starts with a 4-word event header.

    /// Size of entire event, including headers and all channels.
    uint32_t GetTotalSizeInWord();

    /// Size of entire event, including headers and all channels in number of bytes.
    uint32_t GetTotalSizeInByte();

    /// Get number of samples in one event. This does not include event header, but includes all channels.
    uint32_t GetEvtSizeInSamp();

    /// Returns number of 32-bit words in one event (all channels). This does not include the event header.
    uint32_t GetEvtSizeInWord();

    /// Returns event size in bytes (all channels). This does not include the event header.
    uint32_t GetEvtSizeInByte();

    /// Number of ADC samples per channel
    uint32_t GetChanSizeInSamp();

    /// Size of event per channel in number of 32-bit words
    uint32_t GetChanSizeInWord();

    /// Size of event per channel in number of bytes.
    uint32_t GetChanSizeInByte();

    // ---- channel global setting ----

    /// This mask controls which channels are enabled for data recording (bit n = channel n).
    uint32_t ch_enable_mask;

    /// If true, trigger issued when signal goes above threshold. Otherwise it is below threshold.
    bool trig_over_threshold;

    /// If true, trigger overlap is enabled.
    bool trig_overlap;

    // ---- event organization ----

    /// Custom size of number of samples of an event. (not power of 2).
    bool enable_custom_size;

    /// Number of pre-trigger samples.
    uint32_t pre_trig_sample;

    /// Number of post-trigger samples.
    uint32_t post_trig_sample;

    /// Buffer code that divides the memory into 2^buff_code buffers (see BUFFER_ORG).
    uint32_t buff_code;

    // ---- acquisition control ----

    /// Run mode (how acquisition is started).
    V1720_RUNMODE runmode;

    // ---- board firmware ----

    /// ROC firmware version register, filled in by SaberDAQ after the board is opened.
    /// Informational only (exported to HDF5).
    uint32_t board_fw_roc;

    /// AMC firmware version register (of channel 0), filled in by SaberDAQ after the board is opened.
    /// Informational only (exported to HDF5).
    uint32_t board_fw_amc;

    // ---- front panel IO control ----

    /// If true, LVDS front panel will be set as output.
    bool lvds_io_output;

    /// If true, front panel uses TTL signal level. Otherwise NIM.
    bool logic_level_ttl;

    // ---- trigger source and front panel output ----

    /// If enabled, write access to software trigger register will trigger data acquisition.
    bool sw_trig_enable;

    /// If true, software trigger is also propagated to the LEMO output on the front panel.
    bool sw_fp_trigout;

    /// If true, external trigger input will trigger DAQ.
    bool ext_trig_enable;

    /// If true, external trigger received will be propagated to LEMO output on front panel.
    bool ext_fp_trigout;

    /// Local trigger by threshold can generate local trigger for acquisition (bit n = channel n).
    uint32_t local_trig_enable;

    /// Coincidence level used in local auto-trigger. Board triggers when > coin_level. Default 0
    /// maximum value is 7.
    uint32_t coin_level;

    /// length of coincidence window in number of clock cycles.
    /// maximum value is 15.
    uint32_t coin_window;

    /// Local trigger by threshold will output TTL/NIM signal on the LEMO output on the front panel.
    /// This output is not the LVDS signal. Bit n = channel n.
    uint32_t local_fp_trigout;

    /// Returns the size of the binary header written by Serialize, in 32-bit words.
    /// It depends on the lengths of the channel labels and names.
    unsigned int GetHeaderSize();

    /// Writes the parameters as a sequence of 32-bit words into p, which must have room for
    /// 4*GetHeaderSize() bytes. The block starts and ends with the marker 0xad1234ad.
    void Serialize(char* p);

    /// Reads a header written by Serialize from the current position of the file.
    void Deserialize(ifstream& p);

    /// Reads a header written by Serialize from the buffer p. Header versions 0-2 are understood.
    /// Returns without changes if p does not start with the marker 0xad1234ad.
    /// flip is not used.
    void Deserialize(char* p, bool flip = false);

    /// Export the parameter settings into HDF5 file, as attributes of group /adc_<board index>.
    /// The H5 Manager must be managing an open file.
    void ExportHDF5(H5FileManager* h5man);
};

#endif
